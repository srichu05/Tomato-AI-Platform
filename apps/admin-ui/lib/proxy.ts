import { NextRequest } from "next/server";

const HOP_BY_HOP_HEADERS = new Set([
  "connection",
  "keep-alive",
  "proxy-authenticate",
  "proxy-authorization",
  "te",
  "trailer",
  "transfer-encoding",
  "upgrade",
]);

function resolveGatewayOrigin(): string | null {
  const configured =
    process.env.GATEWAY_ORIGIN?.trim() ||
    process.env.NEXT_PUBLIC_API_BASE_URL?.trim() ||
    "";
  if (configured) {
    return configured.replace(/\/+$/, "");
  }
  if (process.env.NODE_ENV === "development") {
    return "http://localhost:8000";
  }
  return null;
}

export async function proxyToGateway(
  req: NextRequest,
  upstreamPath: string
): Promise<Response> {
  const origin = resolveGatewayOrigin();
  if (!origin) {
    return new Response(
      JSON.stringify({
        error: {
          message:
            "GATEWAY_ORIGIN is not configured on this deployment.",
          type: "proxy_configuration_error",
        },
      }),
      {
        status: 500,
        headers: {
          "Content-Type": "application/json",
          "Cache-Control": "no-store",
        },
      }
    );
  }

  const normalizedPath = upstreamPath.startsWith("/")
    ? upstreamPath
    : `/${upstreamPath}`;
  const targetUrl = `${origin}${normalizedPath}${req.nextUrl.search}`;

  const forwardHeaders = new Headers();
  req.headers.forEach((value, key) => {
    const lower = key.toLowerCase();
    if (
      HOP_BY_HOP_HEADERS.has(lower) ||
      lower === "host" ||
      lower === "content-length" ||
      lower === "accept-encoding"
    ) {
      return;
    }
    forwardHeaders.set(key, value);
  });
  // Request uncompressed upstream bytes so SSE chunks stream immediately and
  // response headers stay aligned without decompression mismatches.
  forwardHeaders.set("accept-encoding", "identity");

  const method = req.method.toUpperCase();
  const hasBody = method !== "GET" && method !== "HEAD";
  let body: ArrayBuffer | undefined;
  if (hasBody) {
    const buf = await req.arrayBuffer();
    if (buf.byteLength > 0) {
      body = buf;
    }
  }

  let upstream: Response;
  try {
    upstream = await fetch(targetUrl, {
      method,
      headers: forwardHeaders,
      body,
      cache: "no-store",
      redirect: "manual",
    });
  } catch (err) {
    const message =
      err instanceof Error ? err.message : "Upstream gateway unreachable";
    return new Response(
      JSON.stringify({
        error: {
          message: `Gateway proxy failed: ${message}`,
          type: "bad_gateway",
        },
      }),
      {
        status: 502,
        headers: {
          "Content-Type": "application/json",
          "Cache-Control": "no-store",
        },
      }
    );
  }

  const responseHeaders = new Headers();
  upstream.headers.forEach((value, key) => {
    const lower = key.toLowerCase();
    if (
      HOP_BY_HOP_HEADERS.has(lower) ||
      lower === "content-encoding" ||
      lower === "content-length"
    ) {
      return;
    }
    responseHeaders.set(key, value);
  });

  const contentType = responseHeaders.get("content-type")?.toLowerCase() ?? "";
  if (contentType.includes("text/event-stream")) {
    responseHeaders.set("Cache-Control", "no-cache");
    responseHeaders.set("X-Accel-Buffering", "no");
  }

  const noBodyStatus =
    method === "HEAD" || upstream.status === 204 || upstream.status === 304;

  return new Response(noBodyStatus ? null : upstream.body, {
    status: upstream.status,
    statusText: upstream.statusText,
    headers: responseHeaders,
  });
}

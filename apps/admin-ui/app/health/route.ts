import { NextRequest } from "next/server";
import { proxyToGateway } from "@/lib/proxy";

export const runtime = "nodejs";
export const dynamic = "force-dynamic";
export const maxDuration = 60;

export async function GET(req: NextRequest): Promise<Response> {
  return proxyToGateway(req, "/health");
}

export async function HEAD(req: NextRequest): Promise<Response> {
  return proxyToGateway(req, "/health");
}

"use client";

import { useEffect, useRef, useState } from "react";

export interface SegmentedOption<T extends string> {
  value: T;
  label: string;
}

export function SegmentedControl<T extends string>({
  options,
  value,
  onChange,
  ariaLabel,
  fullWidth = false,
}: {
  options: SegmentedOption<T>[];
  value: T;
  onChange: (value: T) => void;
  ariaLabel: string;
  fullWidth?: boolean;
}) {
  return (
    <div
      role="radiogroup"
      aria-label={ariaLabel}
      className={`inline-flex items-stretch divide-x divide-[#E2DFD7] rounded-[2px] border border-[#E2DFD7] bg-white ${
        fullWidth ? "w-full" : ""
      }`}
    >
      {options.map((opt) => {
        const active = opt.value === value;
        return (
          <button
            key={opt.value}
            type="button"
            role="radio"
            aria-checked={active}
            onClick={() => onChange(opt.value)}
            className={`${
              fullWidth ? "flex-1" : ""
            } whitespace-nowrap px-3 py-1.5 font-mono text-[11px] font-medium uppercase tracking-[0.06em] transition-colors ${
              active
                ? "bg-[#111111] text-white"
                : "bg-white text-[#52524E] hover:bg-[#EFECE4] hover:text-[#111111]"
            }`}
          >
            {opt.label}
          </button>
        );
      })}
    </div>
  );
}

export interface MenuSelectOption {
  value: string;
  label: string;
  meta?: string;
}

export function MenuSelect({
  options,
  value,
  onChange,
  placeholder = "Select…",
  ariaLabel,
  className = "",
  align = "left",
}: {
  options: MenuSelectOption[];
  value: string;
  onChange: (value: string) => void;
  placeholder?: string;
  ariaLabel?: string;
  className?: string;
  align?: "left" | "right";
}) {
  const [open, setOpen] = useState(false);
  const ref = useRef<HTMLDivElement>(null);

  useEffect(() => {
    if (!open) return;
    const onDown = (e: MouseEvent) => {
      if (ref.current && !ref.current.contains(e.target as Node)) setOpen(false);
    };
    const onKey = (e: KeyboardEvent) => {
      if (e.key === "Escape") setOpen(false);
    };
    document.addEventListener("mousedown", onDown);
    document.addEventListener("keydown", onKey);
    return () => {
      document.removeEventListener("mousedown", onDown);
      document.removeEventListener("keydown", onKey);
    };
  }, [open]);

  const selected = options.find((o) => o.value === value);

  return (
    <div ref={ref} className={`relative ${className}`}>
      <button
        type="button"
        aria-label={ariaLabel}
        aria-haspopup="listbox"
        aria-expanded={open}
        onClick={() => setOpen((v) => !v)}
        className={`flex w-full items-center justify-between gap-3 rounded-[2px] border bg-white px-3 py-2 text-left font-mono text-[12px] transition-colors ${
          open ? "border-[#111111]" : "border-[#E2DFD7] hover:border-[#8A8880]"
        }`}
      >
        <span className={`truncate ${selected ? "text-[#111111]" : "text-[#8A8880]"}`}>
          {selected ? selected.label : placeholder}
        </span>
        <span className="shrink-0 font-mono text-[10px] text-[#8A8880]" aria-hidden="true">
          {open ? "▲" : "▼"}
        </span>
      </button>

      {open && (
        <div
          role="listbox"
          className={`absolute z-40 mt-1 max-h-60 min-w-full overflow-y-auto border border-[#111111] bg-white ${
            align === "right" ? "right-0" : "left-0"
          }`}
        >
          {options.length === 0 ? (
            <div className="px-3 py-2 font-mono text-[11px] text-[#8A8880]">No options</div>
          ) : (
            options.map((opt) => {
              const active = opt.value === value;
              return (
                <button
                  key={opt.value}
                  type="button"
                  role="option"
                  aria-selected={active}
                  onClick={() => {
                    onChange(opt.value);
                    setOpen(false);
                  }}
                  className={`flex w-full items-center justify-between gap-4 border-b border-[#E2DFD7] px-3 py-2 text-left font-mono text-[12px] last:border-b-0 transition-colors ${
                    active
                      ? "bg-[#111111] text-white"
                      : "bg-white text-[#111111] hover:bg-[#EFECE4]"
                  }`}
                >
                  <span className="truncate">{opt.label}</span>
                  {opt.meta && (
                    <span
                      className={`shrink-0 text-[10px] uppercase tracking-[0.08em] ${
                        active ? "text-[#D4D4CE]" : "text-[#8A8880]"
                      }`}
                    >
                      {opt.meta}
                    </span>
                  )}
                </button>
              );
            })
          )}
        </div>
      )}
    </div>
  );
}

export function ToggleSwitch({
  checked,
  onChange,
  label,
  id,
}: {
  checked: boolean;
  onChange: (checked: boolean) => void;
  label: React.ReactNode;
  id?: string;
}) {
  return (
    <button
      id={id}
      type="button"
      role="switch"
      aria-checked={checked}
      onClick={() => onChange(!checked)}
      className="inline-flex items-center gap-2.5 text-left"
    >
      <span
        className={`relative inline-flex h-5 w-9 shrink-0 items-center rounded-[2px] border transition-colors ${
          checked ? "border-[#D9381E] bg-[#D9381E]" : "border-[#111111] bg-white"
        }`}
      >
        <span
          className={`inline-block h-3 w-3 transform rounded-[1px] transition-transform ${
            checked ? "translate-x-[18px] bg-white" : "translate-x-[3px] bg-[#111111]"
          }`}
        />
      </span>
      <span className="font-mono text-[11px] text-[#52524E]">{label}</span>
    </button>
  );
}

export function LedgerNotice({
  variant,
  children,
  action,
}: {
  variant: "ok" | "warn" | "err";
  children: React.ReactNode;
  action?: React.ReactNode;
}) {
  const palette = {
    ok: "border-[#047857] bg-[#ECFDF5] text-[#047857]",
    warn: "border-[#B45309] bg-[#FEF3C7] text-[#B45309]",
    err: "border-[#B91C1C] bg-[#FEE2E2] text-[#B91C1C]",
  }[variant];
  const tag = { ok: "OK", warn: "NOTE", err: "ERR" }[variant];

  return (
    <div
      className={`flex flex-wrap items-center justify-between gap-3 border-l-2 px-4 py-2.5 font-mono text-[12px] ${palette}`}
    >
      <div className="flex min-w-0 items-baseline gap-3">
        <span className="shrink-0 text-[10px] font-semibold uppercase tracking-[0.12em]">
          [{tag}]
        </span>
        <span className="min-w-0 font-sans text-[13px]">{children}</span>
      </div>
      {action}
    </div>
  );
}

export function SectionHeader({
  eyebrow,
  title,
  description,
  actions,
}: {
  eyebrow: string;
  title: string;
  description?: React.ReactNode;
  actions?: React.ReactNode;
}) {
  return (
    <div className="flex flex-wrap items-end justify-between gap-4 border-b border-[#E2DFD7] pb-5">
      <div className="min-w-0">
        <div className="ledger-eyebrow">{eyebrow}</div>
        <h1 className="mt-1 font-display text-[28px] font-semibold leading-[1.1] tracking-[-0.03em] text-[#111111] sm:text-[32px]">
          {title}
        </h1>
        {description && (
          <p className="mt-1.5 max-w-[70ch] text-[13px] leading-relaxed text-[#52524E]">
            {description}
          </p>
        )}
      </div>
      {actions && <div className="flex flex-wrap items-center gap-2">{actions}</div>}
    </div>
  );
}

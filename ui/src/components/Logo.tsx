export function Logo({ className }: { className?: string }) {
  return (
    <svg viewBox="0 0 64 64" className={className} aria-hidden="true">
      <rect width="64" height="64" rx="14" fill="#0c4a4b" />
      <path d="M10 24h44" fill="none" stroke="#9fd8d1" strokeWidth="5" strokeLinecap="round" />
      <path
        d="M10 24h12c10 0 10 20 20 20h12"
        fill="none"
        stroke="#ff8a6b"
        strokeWidth="5"
        strokeLinecap="round"
      />
      <circle cx="22" cy="24" r="5.5" fill="#f4faf8" />
    </svg>
  );
}

import Link from "next/link";

export function ProTop({ crumb, children }: { crumb?: string; children?: React.ReactNode }) {
  return (
    <header className="pro-top">
      {/* eslint-disable-next-line @next/next/no-img-element */}
      <img className="brand-badge" src="/icon-192.png" alt="" width={32} height={32} aria-hidden="true" />
      <Link className="pro-brand" href="/">Lookout</Link>
      {crumb ? <span className="pro-crumb">/ {crumb}</span> : null}
      <div className="pro-top-end">{children}</div>
    </header>
  );
}

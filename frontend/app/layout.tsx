import type { Metadata } from "next";
import Link from "next/link";
import "./globals.css";

export const metadata: Metadata = {
  title: "CQC Compliance Assistant",
  description: "Answers questions about CQC regulations and guidance, with cited sources.",
};

export default function RootLayout({ children }: { children: React.ReactNode }) {
  return (
    <html lang="en-GB">
      <body>
        <header className="site-header">
          <div className="wrap header-inner">
            <Link href="/" className="brand">
              CQC Compliance Assistant
            </Link>
            <nav aria-label="Main">
              <Link href="/">Ask</Link>
              <Link href="/dashboard">Monitoring</Link>
              <Link href="/sources">Sources</Link>
            </nav>
          </div>
        </header>
        <main className="wrap">{children}</main>
        <footer className="wrap site-footer">
          <p>
            Contains public sector information from the Care Quality Commission, licensed under the{" "}
            <a href="https://www.nationalarchives.gov.uk/doc/open-government-licence/version/3/">
              Open Government Licence v3.0
            </a>
            . Not affiliated with or endorsed by CQC. Not legal advice.
          </p>
        </footer>
      </body>
    </html>
  );
}

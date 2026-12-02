import { useEffect, useState } from "react";
import { NavLink, Outlet, useLocation } from "react-router";
import { onAuthRequired } from "../auth/authRequired";
import { ApiKeyPrompt } from "./ApiKeyPrompt";
import "./AppShell.css";
import { CollectionSelect } from "./CollectionSelect";
import { NetworkBanner } from "./NetworkBanner";
import { ThemeToggle } from "./ThemeToggle";

const NAV = [
  { to: "/collections", label: "Collections" },
  { to: "/playground", label: "Playground" },
  { to: "/evaluation", label: "Evaluation" },
  { to: "/ingestion", label: "Ingestion" },
  { to: "/system", label: "System" },
];

export function AppShell() {
  const location = useLocation();
  const [needsKey, setNeedsKey] = useState(false);
  useEffect(() => onAuthRequired(() => setNeedsKey(true)), []);

  return (
    <div className="shell">
      <header className="shell-bar">
        <span className="shell-brand">rag-engine</span>
        <nav aria-label="Main">
          <ul>
            {NAV.map((item) => (
              <li key={item.to}>
                <NavLink to={{ pathname: item.to, search: location.search }}>{item.label}</NavLink>
              </li>
            ))}
          </ul>
        </nav>
        <div className="shell-controls">
          <CollectionSelect />
          <ThemeToggle />
        </div>
      </header>
      <NetworkBanner />
      {needsKey && <ApiKeyPrompt onSaved={() => setNeedsKey(false)} />}
      <main className="shell-main">
        <Outlet />
      </main>
    </div>
  );
}

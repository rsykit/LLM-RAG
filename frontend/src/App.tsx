import { lazy, Suspense, useEffect, useState } from "react";
import Chat from "./components/Chat";

// Charts are only downloaded when the Insights tab is opened
const Insights = lazy(() => import("./components/Insights"));

type Tab = "ask" | "insights";

export default function App() {
  // The tab follows the URL hash, so /#insights is a shareable link
  const fromHash = (): Tab => (window.location.hash === "#insights" ? "insights" : "ask");
  const [tab, setTabState] = useState<Tab>(fromHash);
  useEffect(() => {
    const onHash = () => setTabState(fromHash());
    window.addEventListener("hashchange", onHash);
    return () => window.removeEventListener("hashchange", onHash);
  }, []);
  const setTab = (t: Tab) => { window.location.hash = t === "ask" ? "" : t; setTabState(t); };

  return (
    <div className="app">
      <header className="topbar">
        <div className="brand">
          <span className="logo" aria-hidden>◆</span>
          <div>
            <h1>Olist Analytics Assistant</h1>
            <p>96k orders · 41k reviews · SQL + RAG</p>
          </div>
        </div>
        <nav className="tabs" role="tablist">
          <button role="tab" aria-selected={tab === "ask"} onClick={() => setTab("ask")}>
            Ask
          </button>
          <button role="tab" aria-selected={tab === "insights"} onClick={() => setTab("insights")}>
            Insights
          </button>
        </nav>
      </header>

      {/* Keep Chat mounted so the conversation survives switching tabs */}
      <main style={{ display: tab === "ask" ? "block" : "none" }}>
        <Chat />
      </main>
      {tab === "insights" && (
        <main>
          <Suspense fallback={<p className="muted center">Loading insights…</p>}>
            <Insights />
          </Suspense>
        </main>
      )}
    </div>
  );
}

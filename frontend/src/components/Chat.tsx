import { useEffect, useRef, useState } from "react";
import { api, DEFAULT_SETTINGS, type AskResponse, type Settings } from "../api";
import Message from "./Message";
import SettingsPanel from "./SettingsPanel";

type Turn = { question: string; response?: AskResponse; error?: string };

export default function Chat() {
  const [turns, setTurns] = useState<Turn[]>([]);
  const [input, setInput] = useState("");
  const [loading, setLoading] = useState(false);
  const [examples, setExamples] = useState<string[]>([]);
  const [settings, setSettings] = useState<Settings>(DEFAULT_SETTINGS);
  const bottom = useRef<HTMLDivElement>(null);

  useEffect(() => {
    api.examples().then(setExamples).catch(() => setExamples([]));
  }, []);

  useEffect(() => {
    bottom.current?.scrollIntoView({ behavior: "smooth" });
  }, [turns, loading]);

  async function ask(question: string) {
    const q = question.trim();
    if (q.length < 3 || loading) return;
    setInput("");
    setLoading(true);
    setTurns((t) => [...t, { question: q }]);
    try {
      const response = await api.ask(q, settings);
      setTurns((t) => t.map((turn, i) => (i === t.length - 1 ? { ...turn, response } : turn)));
    } catch (e) {
      const error = e instanceof Error ? e.message : "Something went wrong";
      setTurns((t) => t.map((turn, i) => (i === t.length - 1 ? { ...turn, error } : turn)));
    } finally {
      setLoading(false);
    }
  }

  return (
    <div className="chat">
      <aside className="sidebar">
        <h2>Try asking</h2>
        <div className="examples">
          {examples.map((q) => (
            <button key={q} className="example" onClick={() => ask(q)} disabled={loading}>
              {q}
            </button>
          ))}
        </div>
        <SettingsPanel settings={settings} onChange={setSettings} />
        {turns.length > 0 && (
          <button className="link" onClick={() => setTurns([])} disabled={loading}>
            Clear chat
          </button>
        )}
      </aside>

      <section className="conversation">
        {turns.length === 0 && (
          <div className="empty">
            <h2>Ask your data</h2>
            <p>
              Questions about numbers go to SQL, questions about opinions search customer
              reviews, and mixed questions use both. Every answer shows its SQL and sources.
            </p>
          </div>
        )}

        {turns.map((turn, i) => (
          <div key={i} className="turn">
            <div className="bubble user">{turn.question}</div>
            {turn.response && <Message res={turn.response} />}
            {turn.error && <div className="bubble error">⚠ {turn.error}</div>}
            {!turn.response && !turn.error && (
              <div className="bubble assistant thinking" aria-live="polite">
                <span className="dot" />
                <span className="dot" />
                <span className="dot" />
              </div>
            )}
          </div>
        ))}
        <div ref={bottom} />

        <form
          className="composer"
          onSubmit={(e) => {
            e.preventDefault();
            ask(input);
          }}
        >
          <input
            value={input}
            onChange={(e) => setInput(e.target.value)}
            placeholder="Ask about orders, revenue, deliveries or reviews..."
            maxLength={500}
            aria-label="Question"
          />
          <button type="submit" disabled={loading || input.trim().length < 3}>
            {loading ? "…" : "Ask"}
          </button>
        </form>
      </section>
    </div>
  );
}

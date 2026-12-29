import { Trash2, X } from "lucide-react";
import { useEffect, useRef, useState } from "react";
import { formatTime } from "../utils/formatTime";
import Typewriter from "./Typewriter";

export default function HistoryPanel({ messages, mobileOpen, onClear, onMobileClose }) {
  const bottomRef = useRef(null);
  const [animatedKeys, setAnimatedKeys] = useState(() => new Set());

  useEffect(() => {
    if (typeof bottomRef.current?.scrollIntoView === "function") {
      bottomRef.current.scrollIntoView({ behavior: "smooth" });
    }
  }, [messages]);

  if (messages.length === 0) return null;

  return (
    <>
      {mobileOpen && (
        <button
          type="button"
          aria-label="Close conversation history"
          onClick={onMobileClose}
          className="fixed inset-0 z-40 bg-black/65 backdrop-blur-sm md:hidden"
        />
      )}
      <aside
        aria-label="Conversation history"
        className={`${
          mobileOpen ? "flex" : "hidden"
        } fixed inset-x-3 bottom-3 top-20 z-50 flex-col overflow-hidden rounded-2xl border bg-black/90 p-3 text-xs backdrop-blur-xl md:absolute md:bottom-auto md:left-4 md:right-auto md:top-4 md:flex md:max-h-[60vh] md:w-64 md:bg-black/50`}
        style={{
          borderColor: "var(--th-border)",
          color: "var(--th-text)",
          boxShadow: "0 0 32px var(--th-primary-glow)",
        }}
      >
        <div className="mb-3 flex items-center justify-between border-b pb-2" style={{ borderColor: "var(--th-border)" }}>
          <span className="font-orbitron text-[0.65rem] uppercase tracking-widest font-bold" style={{ color: "var(--th-primary)" }}>
            COMM LOG
          </span>
          <div className="flex items-center gap-1">
            <button
              type="button"
              onClick={onClear}
              aria-label="Clear conversation history"
              title="Clear conversation history"
              className="grid h-7 w-7 place-items-center rounded-full text-neutral-400 hover:text-white transition hover:bg-white/10"
            >
              <Trash2 size={13} />
            </button>
            <button
              type="button"
              onClick={onMobileClose}
              aria-label="Close history panel"
              className="grid h-7 w-7 place-items-center rounded-full text-neutral-400 hover:text-white transition hover:bg-white/10 md:hidden"
            >
              <X size={14} />
            </button>
          </div>
        </div>
        <div className="min-h-0 flex-1 overflow-y-auto space-y-3 font-mono text-[11px] scrollbar-hide">
          {messages.map((msg, index) => {
            const key = msg.id || `${msg.role}-${msg.createdAt || index}-${index}`;
            const shouldAnimate =
              msg.role === "assistant" &&
              index === messages.length - 1 &&
              !animatedKeys.has(key);

            return (
              <div key={key} className="flex items-start gap-2">
                <div className="min-w-0 flex-1">
                  <div className="mb-0.5 flex items-center gap-2">
                    <span className="uppercase font-bold text-[10px]" style={{ color: "var(--th-primary)" }}>
                      {msg.role}:
                    </span>
                    {formatTime(msg.createdAt) && (
                      <time className="text-[9px] opacity-40">{formatTime(msg.createdAt)}</time>
                    )}
                  </div>
                  <div className="break-words leading-relaxed text-neutral-200">
                    {shouldAnimate && !msg.streamed ? (
                      <Typewriter
                        text={msg.text}
                        speed={4}
                        onComplete={() => {
                          setAnimatedKeys((prev) => new Set(prev).add(key));
                        }}
                      />
                    ) : (
                      <span>{msg.text}</span>
                    )}
                    {msg.suggestedAction?.type === "open_url" && (
                      <a
                        href={msg.suggestedAction.url}
                        target="_blank"
                        rel="noopener noreferrer"
                        className="mt-2 block underline underline-offset-2"
                        style={{ color: "var(--th-primary)" }}
                      >
                        {msg.suggestedAction.label}
                      </a>
                    )}
                    {Array.isArray(msg.citations) && msg.citations.length > 0 && (
                      <div className="mt-1.5 flex flex-wrap gap-1">
                        {msg.citations.map((item, idx) => {
                          const label = item?.citation || item?.source || String(item);
                          return (
                            <span
                              key={`${label}-${idx}`}
                              className="px-1.5 py-0.5 rounded border text-[9px] font-mono opacity-80"
                              style={{ borderColor: "var(--th-border)", color: "var(--th-primary)" }}
                            >
                              {label}
                            </span>
                          );
                        })}
                      </div>
                    )}
                  </div>
                </div>
              </div>
            );
          })}
          <div ref={bottomRef} />
        </div>
      </aside>
    </>
  );
}

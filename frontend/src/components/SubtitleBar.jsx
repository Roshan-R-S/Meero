import { motion as Motion, AnimatePresence } from "framer-motion";
import Typewriter from "./Typewriter";

export default function SubtitleBar({
  messages = [],
  enabled = true,
  assistantName = "MEERO",
  streamingText = "",
  hideOnDesktop = false,
}) {
  if (!enabled) return null;
  if ((!messages || messages.length === 0) && !streamingText) return null;

  const lastUserMessage = [...messages].reverse().find((m) => m.role === "user");
  const lastAssistantMessage = [...messages].reverse().find((m) => m.role === "assistant");
  const activeAssistantText = streamingText || lastAssistantMessage?.text || "";

  if (!lastUserMessage && !activeAssistantText) return null;

  return (
    <AnimatePresence>
      <Motion.div
        key="subtitle-bar"
        initial={{ opacity: 0, y: 6 }}
        animate={{ opacity: 1, y: 0 }}
        exit={{ opacity: 0, y: -6 }}
        transition={{ duration: 0.2 }}
        className={`${
          hideOnDesktop ? "md:hidden " : ""
        }w-full max-w-lg px-3.5 py-2.5 rounded-lg border backdrop-blur-md z-20 my-2 shadow-lg`}
        style={{
          background: "rgba(10, 14, 23, 0.75)",
          borderColor: "var(--th-border)",
          boxShadow: "0 0 16px var(--th-primary-subtle)",
        }}
        data-testid="subtitle-bar"
      >
        {lastUserMessage && (
          <div
            className="flex items-baseline gap-2 font-mono text-[11px] mb-1"
            style={{ color: "var(--th-text-dim)" }}
          >
            <span className="font-bold tracking-wider select-none shrink-0" style={{ color: "var(--th-primary)" }}>
              YOU ›
            </span>
            <span className="truncate">{lastUserMessage.text}</span>
          </div>
        )}

        {activeAssistantText && (
          <div className="flex items-start gap-2 text-xs md:text-sm" style={{ color: "var(--th-text)" }}>
            <span
              className="font-orbitron text-[10px] font-bold tracking-widest shrink-0 mt-0.5 select-none"
              style={{ color: "var(--th-primary)" }}
            >
              {`${assistantName.toUpperCase()} ›`}
            </span>
            <div className="flex-1 font-sans leading-relaxed break-words [&_p]:m-0">
              {streamingText ? (
                <span className={streamingText === "Thinking..." ? "opacity-70 animate-pulse" : ""}>
                  {streamingText}
                </span>
              ) : lastAssistantMessage?.streamed ? (
                <span>{activeAssistantText}</span>
              ) : (
                <Typewriter
                  key={lastAssistantMessage?.createdAt || activeAssistantText}
                  text={activeAssistantText}
                  speed={4}
                />
              )}
              {!streamingText &&
                Array.isArray(lastAssistantMessage?.citations) &&
                lastAssistantMessage.citations.length > 0 && (
                  <div className="mt-1.5 flex flex-wrap gap-1">
                    {lastAssistantMessage.citations.map((item, idx) => {
                      const label = item?.citation || item?.source || String(item);
                      return (
                        <span
                          key={`${label}-${idx}`}
                          className="px-1.5 py-0.5 rounded border text-[9px] font-mono opacity-85"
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
        )}
      </Motion.div>
    </AnimatePresence>
  );
}

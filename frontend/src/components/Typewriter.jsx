import React, { useEffect, useRef, useState } from "react";
import ReactMarkdown from "react-markdown";

const shouldRenderInstantly = () => {
  if (typeof window === "undefined") return true;
  if (navigator.webdriver) return true;
  if (window.matchMedia?.("(prefers-reduced-motion: reduce)")?.matches) return true;
  return false;
};

const Typewriter = ({ text = "", speed = 8, onComplete }) => {
  const instant = shouldRenderInstantly();
  const [progress, setProgress] = useState({ text, index: 0 });
  const completedTextRef = useRef(null);

  const currentIndex = progress.text === text ? progress.index : 0;
  const displayedText = text.slice(0, currentIndex);

  useEffect(() => {
    if (instant) {
      if (completedTextRef.current !== text) {
        completedTextRef.current = text;
        onComplete?.();
      }
      return;
    }

    if (currentIndex < text.length) {
      const timeout = setTimeout(() => {
        setProgress({ text, index: currentIndex + 1 });
      }, speed);

      return () => clearTimeout(timeout);
    } else if (currentIndex === text.length && completedTextRef.current !== text) {
      completedTextRef.current = text;
      onComplete?.();
    }
  }, [currentIndex, text, speed, onComplete, instant]);

  if (instant) {
    return <ReactMarkdown>{text}</ReactMarkdown>;
  }

  return <ReactMarkdown>{displayedText}</ReactMarkdown>;
};

export default Typewriter;

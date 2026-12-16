export class NDJSONParseError extends Error {
  constructor(message, { line = "", cause = null } = {}) {
    super(message, { cause });
    this.name = "NDJSONParseError";
    this.line = line;
  }
}

export class StreamInactivityError extends Error {
  constructor() {
    super("The response stream became inactive.");
    this.name = "StreamInactivityError";
    this.code = "stream_inactivity_timeout";
  }
}

const readWithTimeout = async (reader, inactivityMs) => {
  if (!inactivityMs) return reader.read();
  let timer;
  try {
    return await Promise.race([
      reader.read(),
      new Promise((_, reject) => {
        timer = setTimeout(() => reject(new StreamInactivityError()), inactivityMs);
      }),
    ]);
  } finally {
    clearTimeout(timer);
  }
};

const parseRecord = (line) => {
  try {
    return JSON.parse(line);
  } catch (cause) {
    throw new NDJSONParseError("Malformed NDJSON record.", { line, cause });
  }
};

export const parseNDJSONStream = async (
  stream,
  onRecord,
  { inactivityMs = 30_000 } = {},
) => {
  if (!stream?.getReader) throw new TypeError("A readable byte stream is required.");
  const reader = stream.getReader();
  const decoder = new TextDecoder();
  let buffer = "";

  try {
    while (true) {
      const { value, done } = await readWithTimeout(reader, inactivityMs);
      if (done) break;
      buffer += decoder.decode(value, { stream: true });
      const lines = buffer.split("\n");
      buffer = lines.pop() || "";
      for (const line of lines) {
        const trimmed = line.trim();
        if (trimmed) await onRecord?.(parseRecord(trimmed));
      }
    }

    buffer += decoder.decode();
    const finalRecord = buffer.trim();
    if (finalRecord) await onRecord?.(parseRecord(finalRecord));
  } catch (error) {
    await reader.cancel(error).catch(() => {});
    throw error;
  } finally {
    reader.releaseLock?.();
  }
};

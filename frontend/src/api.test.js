import { afterEach, describe, expect, test, vi } from "vitest";

afterEach(() => {
  vi.resetModules();
  vi.unstubAllEnvs();
  vi.doUnmock("axios");
});

describe("api config", () => {
  test("uses VITE_API_URL when provided", async () => {
    vi.resetModules();
    vi.stubEnv("VITE_API_URL", "http://api.example.test");

    const { API_URL } = await import("./api");

    expect(API_URL).toBe("http://api.example.test");
  });

  test("falls back to local backend URL", async () => {
    vi.resetModules();
    vi.stubEnv("VITE_API_URL", "");

    const { API_URL } = await import("./api");

    expect(API_URL).toBe("http://127.0.0.1:8000");
  });

  test("sends API key header when configured", async () => {
    const post = vi.fn().mockResolvedValue({ data: { response: "ok" } });
    const create = vi.fn().mockReturnValue({ post });
    vi.stubEnv("VITE_MEERO_API_KEY", "secret-key");
    vi.doMock("axios", () => ({
      default: { create },
    }));

    const { sendCommand } = await import("./api");
    await sendCommand("hello");

    expect(post).toHaveBeenCalledWith(
      "/command",
      expect.objectContaining({
        command: "hello",
        mode: "voice",
        approval_token: null,
      }),
      { timeout: 45000, signal: undefined },
    );
    expect(create).toHaveBeenCalledWith({
      baseURL: "http://127.0.0.1:8000",
      headers: { "x-meero-api-key": "secret-key" },
      withCredentials: true,
    });
  });

  test("omits API key header when not configured", async () => {
    const post = vi.fn().mockResolvedValue({ data: { response: "ok" } });
    const create = vi.fn().mockReturnValue({ post });
    vi.stubEnv("VITE_MEERO_API_KEY", "");
    vi.doMock("axios", () => ({
      default: { create },
    }));

    const { sendCommand } = await import("./api");
    await sendCommand("hello");

    expect(post).toHaveBeenCalledWith(
      "/command",
      expect.objectContaining({
        command: "hello",
        mode: "voice",
        approval_token: null,
      }),
      { timeout: 45000, signal: undefined },
    );
    expect(create).toHaveBeenCalledWith({
      baseURL: "http://127.0.0.1:8000",
      headers: {},
      withCredentials: true,
    });
  });

  test("sends local voice audio and options as protected multipart form data", async () => {
    const post = vi.fn().mockResolvedValue({
      data: { response: "ok", audio_base64: null },
    });
    const create = vi.fn().mockReturnValue({ post });
    vi.stubEnv("VITE_MEERO_API_KEY", "voice-key");
    vi.doMock("axios", () => ({
      default: { create },
    }));

    const { sendVoiceCommand } = await import("./api");
    const audio = new Blob(["wav"], { type: "audio/wav" });
    await sendVoiceCommand(audio, {
      synthesize: false,
      approvalToken: "opaque-token",
    });

    const [url, form, options] = post.mock.calls[0];
    expect(url).toBe("/voice-command");
    expect(form).toBeInstanceOf(FormData);
    expect(form.get("audio")).toBeInstanceOf(File);
    expect(form.get("audio").name).toBe("command.wav");
    expect(form.get("synthesize")).toBe("false");
    expect(form.get("approval_token")).toBe("opaque-token");
    expect(form.get("command_id")).toBeTruthy();
    expect(form.get("session_id")).toBeTruthy();
    expect(options).toEqual({ timeout: 120000 });
    expect(create).toHaveBeenCalledWith({
      baseURL: "http://127.0.0.1:8000",
      headers: { "x-meero-api-key": "voice-key" },
      withCredentials: true,
    });
  });

  test("prefers debug health when available", async () => {
    const get = vi.fn().mockResolvedValue({
      data: { status: "ok", web_safe_mode: true },
    });
    const create = vi.fn().mockReturnValue({ get });
    vi.stubEnv("VITE_MEERO_API_KEY", "secret-key");
    vi.doMock("axios", () => ({
      default: { create },
    }));

    const { getHealth } = await import("./api");
    const result = await getHealth();

    expect(get).toHaveBeenCalledWith(
      "/debug/health",
      { timeout: 3000 },
    );
    expect(result).toEqual({ status: "ok", web_safe_mode: true, detailed: true });
  });

  test("falls back to public health when debug health is unavailable", async () => {
    const get = vi
      .fn()
      .mockRejectedValueOnce(new Error("unauthorized"))
      .mockResolvedValueOnce({ data: { status: "ok" } });
    const create = vi.fn().mockReturnValue({ get });
    vi.doMock("axios", () => ({
      default: { create },
    }));

    const { getHealth } = await import("./api");
    const result = await getHealth();

    expect(get).toHaveBeenNthCalledWith(
      1,
      "/debug/health",
      { timeout: 3000 }
    );
    expect(get).toHaveBeenNthCalledWith(2, "/health", { timeout: 3000 });
    expect(result).toEqual({ status: "ok", detailed: false });
  });

  test("keeps the server online for HTTP validation errors", async () => {
    const post = vi.fn().mockRejectedValue({
      response: { status: 422, data: { detail: "invalid command", code: "invalid_command" } },
    });
    vi.doMock("axios", () => ({ default: { create: () => ({ post }) } }));
    const reachable = vi.fn();
    window.addEventListener("meero:server-reachable", (event) => reachable(event.detail.reachable), { once: true });

    const { sendCommand } = await import("./api");
    await expect(sendCommand("hello")).rejects.toMatchObject({
      status: 422,
      code: "invalid_command",
      reachable: true,
      retryable: false,
    });
    expect(reachable).toHaveBeenCalledWith(true);
  });

  test("marks transport failures offline", async () => {
    const post = vi.fn().mockRejectedValue({ code: "ERR_NETWORK", message: "Network Error" });
    vi.doMock("axios", () => ({ default: { create: () => ({ post }) } }));
    const reachable = vi.fn();
    window.addEventListener("meero:server-reachable", (event) => reachable(event.detail.reachable), { once: true });

    const { sendCommand } = await import("./api");
    await expect(sendCommand("hello")).rejects.toMatchObject({
      code: "offline",
      reachable: false,
      retryable: true,
    });
    expect(reachable).toHaveBeenCalledWith(false);
  });

  test("exportMemory and clearMemory include active session_id", async () => {
    const get = vi.fn().mockResolvedValue({ data: [] });
    const del = vi.fn().mockResolvedValue({ data: { status: "memory_cleared" } });
    vi.doMock("axios", () => ({ default: { create: () => ({ get, delete: del }) } }));

    const { exportMemory, clearMemory } = await import("./api");
    await exportMemory({ sessionId: "sess-123" });
    await clearMemory({ sessionId: "sess-123" });

    expect(get).toHaveBeenCalledWith("/memory", expect.objectContaining({ params: { session_id: "sess-123" } }));
    expect(del).toHaveBeenCalledWith("/memory", expect.objectContaining({ params: { session_id: "sess-123" } }));
  });

  test("getGovernanceSummary fetches /governance/summary safely", async () => {
    const get = vi.fn().mockResolvedValue({ data: { ai_fallback_mode: "neural_only" } });
    vi.doMock("axios", () => ({ default: { create: () => ({ get }) } }));

    const { getGovernanceSummary } = await import("./api");
    const result = await getGovernanceSummary();

    expect(get).toHaveBeenCalledWith("/governance/summary", { timeout: 3000 });
    expect(result).toEqual({ ai_fallback_mode: "neural_only" });
  });
});

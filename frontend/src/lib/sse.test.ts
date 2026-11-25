import { describe, expect, it } from "vitest";
import { frameToEvent } from "./api";
import { SseParser, parseFrame } from "./sse";

describe("SseParser", () => {
  it("parses complete frames", () => {
    const p = new SseParser();
    const frames = p.push('event: plan\ndata: {"text":"look"}\n\nevent: answer_delta\ndata: {"delta":"Hi"}\n\n');
    expect(frames).toEqual([
      { event: "plan", data: '{"text":"look"}' },
      { event: "answer_delta", data: '{"delta":"Hi"}' },
    ]);
  });

  it("buffers a frame split across chunks, even in the middle of a line", () => {
    const p = new SseParser();
    expect(p.push("event: answ")).toEqual([]);
    expect(p.push('er_delta\ndata: {"delta":"a')).toEqual([]);
    expect(p.push('b"}\n')).toEqual([]);
    expect(p.push("\n")).toEqual([{ event: "answer_delta", data: '{"delta":"ab"}' }]);
  });

  it("handles CRLF line endings and ignores keep-alive comments", () => {
    const p = new SseParser();
    const frames = p.push(": keepalive\n\nevent: notice\r\ndata: {\"message\":\"x\"}\r\n\r\n");
    expect(frames).toEqual([{ event: "notice", data: '{"message":"x"}' }]);
  });

  it("joins multi-line data and defaults the event name", () => {
    expect(parseFrame("data: a\ndata: b")).toEqual({ event: "message", data: "a\nb" });
    expect(parseFrame(": only a comment")).toBeNull();
  });
});

describe("frameToEvent", () => {
  it("types the backend events", () => {
    expect(frameToEvent("answer_delta", '{"delta":"x"}')).toEqual({ type: "answer_delta", delta: "x" });
    expect(frameToEvent("answer_reset", '{"reason":"tool_call"}')).toEqual({ type: "answer_reset", reason: "tool_call" });
    const tc = frameToEvent("tool_call", '{"id":"a","step":1,"name":"search","arguments":{},"model":"groq:x"}');
    expect(tc).toMatchObject({ type: "tool_call", name: "search", model: "groq:x" });
    const done = frameToEvent("done", '{"turn_id":"t","conversation_id":"c","status":"done","usage":{"tokens":5}}');
    expect(done).toMatchObject({ type: "done", done: { turn_id: "t", usage: { tokens: 5 } } });
    expect(frameToEvent("citations", '{"citations":[{"n":1,"chunk_id":3}]}')).toMatchObject({ type: "citations" });
  });

  it("returns null for unknown events and malformed JSON", () => {
    expect(frameToEvent("mystery", "{}")).toBeNull();
    expect(frameToEvent("plan", "{not json")).toBeNull();
  });
});

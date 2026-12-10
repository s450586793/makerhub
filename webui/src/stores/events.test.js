import { describe, it, expect, vi, beforeEach } from "vitest";

class FakeES {
  static instances = [];
  constructor(url, opts) {
    this.url = url;
    this.opts = opts;
    this.listeners = {};
    this.close = vi.fn();
    FakeES.instances.push(this);
  }
  addEventListener(t, fn) {
    (this.listeners[t] ||= []).push(fn);
  }
  emit(t, data, id) {
    (this.listeners[t] || []).forEach((fn) =>
      fn({ data: JSON.stringify(data), lastEventId: id }),
    );
  }
}

beforeEach(() => {
  FakeES.instances = [];
  globalThis.EventSource = FakeES;
  vi.resetModules();
});

describe("subscribeEvents", () => {
  it("多个订阅者共享一个 EventSource 并按前缀分发", async () => {
    const { subscribeEvents, EVENT_TOPICS } = await import("./events.js");
    expect(EVENT_TOPICS).toEqual([
      "job.created",
      "job.updated",
      "job.progress",
      "gate.updated",
      "verification.updated",
      "refresh",
    ]);

    const a = vi.fn();
    const b = vi.fn();
    const ua = subscribeEvents(["job."], a);
    const ub = subscribeEvents(["gate."], b);

    expect(FakeES.instances).toHaveLength(1);
    expect(FakeES.instances[0].url).toBe("/api/events");
    expect(FakeES.instances[0].opts).toEqual({ withCredentials: true });

    FakeES.instances[0].emit("job.updated", { id: 1, state: "running" }, "7");
    expect(a).toHaveBeenCalledWith(
      "job.updated",
      { id: 1, state: "running" },
      "7",
    );
    expect(b).not.toHaveBeenCalled();

    ua();
    expect(FakeES.instances[0].close).not.toHaveBeenCalled();
    ub();
    expect(FakeES.instances[0].close).toHaveBeenCalledTimes(1);
  });

  it("重复退订幂等，全部退订后再次订阅会重建 EventSource", async () => {
    const { subscribeEvents } = await import("./events.js");
    const fn1 = vi.fn();
    const u1 = subscribeEvents(["job."], fn1);
    u1();
    u1();
    expect(FakeES.instances[0].close).toHaveBeenCalledTimes(1);

    const fn2 = vi.fn();
    const u2 = subscribeEvents(["job."], fn2);
    expect(FakeES.instances).toHaveLength(2);
    FakeES.instances[1].emit("job.created", { id: 2 }, "8");
    expect(fn1).not.toHaveBeenCalled();
    expect(fn2).toHaveBeenCalledWith("job.created", { id: 2 }, "8");
    u2();
    expect(FakeES.instances[1].close).toHaveBeenCalledTimes(1);
  });
});

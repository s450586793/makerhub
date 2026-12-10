import { describe, it, expect, vi, beforeEach, afterEach } from "vitest";
import { defineComponent } from "vue";
import { mount, flushPromises } from "@vue/test-utils";
import { apiRequest } from "../api/client.js";
import { subscribeEvents, EVENT_TOPICS } from "./events.js";
import { useAttention } from "./attention.js";

vi.mock("../api/client.js", () => ({
  apiRequest: vi.fn(),
}));

const unsubscribeSpy = vi.fn();
vi.mock("./events.js", async (importOriginal) => {
  const actual = await importOriginal();
  return {
    ...actual,
    subscribeEvents: vi.fn(() => unsubscribeSpy),
  };
});

describe("useAttention", () => {
  const mounted = [];

  function mountConsumer() {
    let result;
    const Comp = defineComponent({
      setup() {
        result = useAttention();
        return result;
      },
      render: () => null,
    });
    const wrapper = mount(Comp);
    mounted.push(wrapper);
    return { wrapper, result };
  }

  beforeEach(() => {
    vi.useFakeTimers();
    vi.clearAllMocks();
    unsubscribeSpy.mockClear();
    subscribeEvents.mockReturnValue(unsubscribeSpy);
  });

  afterEach(() => {
    while (mounted.length > 0) {
      mounted.pop().unmount();
    }
    vi.useRealTimers();
  });

  it("shares one fetch between consumers and refreshes on SSE with debounce", async () => {
    apiRequest.mockResolvedValue({ items: [] });
    const A = defineComponent({ setup: () => useAttention(), render: () => null });
    const a = mount(A);
    const b = mount(A);
    mounted.push(a, b);
    await flushPromises();

    expect(apiRequest).toHaveBeenCalledTimes(1);
    expect(apiRequest).toHaveBeenCalledWith("/api/verification/attention");
    expect(subscribeEvents).toHaveBeenCalledTimes(1);

    const [prefixes, onEvent] = subscribeEvents.mock.calls[0];
    expect(prefixes).toEqual(["gate.", "verification."]);

    onEvent("gate.updated", {});
    onEvent("verification.updated", {});
    await vi.advanceTimersByTimeAsync(299);
    expect(apiRequest).toHaveBeenCalledTimes(1);
    await vi.advanceTimersByTimeAsync(1);
    await flushPromises();
    expect(apiRequest).toHaveBeenCalledTimes(2);

    a.unmount();
    expect(unsubscribeSpy).not.toHaveBeenCalled();
    b.unmount();
    expect(unsubscribeSpy).toHaveBeenCalledTimes(1);
  });

  it("registers verification topics for the shared EventSource", () => {
    expect(EVENT_TOPICS).toEqual(
      expect.arrayContaining(["gate.updated", "verification.updated"]),
    );
  });

  it("sets typed error message on fetch failure and clears on subsequent success", async () => {
    apiRequest.mockRejectedValueOnce(new Error("代理连接被重置"));
    const { result } = mountConsumer();
    await flushPromises();

    expect(result.error.value).toBe("无法获取待处理事项：代理连接被重置");

    apiRequest.mockResolvedValueOnce({ items: [{ key: "cn:info", card: "info" }] });
    await result.refresh();

    expect(result.error.value).toBe("");
    expect(result.items.value).toEqual([{ key: "cn:info", card: "info" }]);
  });
});

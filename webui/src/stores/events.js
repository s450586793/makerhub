export const EVENT_TOPICS = [
  "job.created",
  "job.updated",
  "job.progress",
  "gate.updated",
  "verification.updated",
  "refresh",
];

const subscribers = new Set();
let source = null;

function dispatch(topic, event) {
  let data;
  try {
    data = JSON.parse(event.data);
  } catch {
    return;
  }
  for (const sub of [...subscribers]) {
    if (!subscribers.has(sub)) {
      continue;
    }
    if (sub.prefixes.some((prefix) => topic.startsWith(prefix))) {
      sub.onEvent(topic, data, event.lastEventId);
    }
  }
}

function ensureSource() {
  if (source || typeof EventSource === "undefined") {
    return;
  }
  const es = new EventSource("/api/events", { withCredentials: true });
  for (const topic of EVENT_TOPICS) {
    es.addEventListener(topic, (event) => dispatch(topic, event));
  }
  source = es;
}

export function subscribeEvents(prefixes, onEvent) {
  const normalizedPrefixes = Array.isArray(prefixes)
    ? prefixes.filter((prefix) => typeof prefix === "string" && prefix.length > 0)
    : typeof prefixes === "string" && prefixes.length > 0
      ? [prefixes]
      : [];

  const subscriber = {
    prefixes: normalizedPrefixes,
    onEvent,
  };

  subscribers.add(subscriber);
  ensureSource();

  return () => {
    if (!subscribers.has(subscriber)) {
      return;
    }
    subscribers.delete(subscriber);
    if (subscribers.size === 0 && source) {
      source.close();
      source = null;
    }
  };
}

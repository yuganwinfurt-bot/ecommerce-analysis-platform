let counter = 0

export function newClientMessageId() {
  if (globalThis.crypto?.randomUUID) return globalThis.crypto.randomUUID()
  counter += 1
  return `${Date.now()}-${counter}-${Math.random().toString(16).slice(2, 10)}`
}

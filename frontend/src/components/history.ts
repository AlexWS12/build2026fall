import type { HistoryEntry } from '../api/types'

/**
 * Whether a request was a trim (the timeline's handles: keep_range, as the user). A trim writes
 * a cut at each end it moves, while the review queue's Cut writes one, so a hand edit of exactly
 * two cuts is a trim. A single cut can be either (a trim from one end, or a review cut): the
 * history doesn't say which tool wrote it, so that one stays "cut" (old bug 7).
 */
export function isTrim(entry: HistoryEntry): boolean {
  return entry.source === 'user' && entry.kinds.length === 2 && entry.kinds.every((k) => k === 'cut')
}

/** The edits a request made, each kind once, in words: "add mask, cut". */
export function kindsLabel(entry: HistoryEntry): string {
  if (isTrim(entry)) return 'trim'
  return [...new Set(entry.kinds)].map((kind) => kind.replaceAll('_', ' ')).join(', ')
}

/** What to call a request: the chat message, or the edits it made when it wasn't typed. */
export function requestLabel(entry: HistoryEntry): string {
  if (entry.text) return entry.text
  const kinds = kindsLabel(entry)
  if (!kinds) return entry.request_id
  return `${entry.source === 'user' ? 'Hand edit' : 'Edit'}: ${kinds}`
}

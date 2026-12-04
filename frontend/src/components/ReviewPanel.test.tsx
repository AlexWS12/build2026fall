import { render, screen } from '@testing-library/react'
import { expect, test } from 'vitest'
import type { ReviewItem, ReviewReply } from '../api/types'
import { ReviewPanel } from './ReviewPanel'

// F-51: a standing rule's stretch can be cut, but not confirmed (confirmations are per track and
// a rule change doesn't erase them).

const item = (over: Partial<ReviewItem>): ReviewItem => ({
  item_id: 'rv_1',
  kind: 'lost',
  track_id: 'trk_1',
  label: 'face',
  start: 2,
  end: 5,
  effect: { type: 'blur', padding: 0.15, strength: null },
  op_id: 'op_1',
  request_id: 'r_1',
  rule_id: null,
  ...over,
})

function show(items: ReviewItem[]) {
  const review: ReviewReply = { analysed: true, items, held_seconds: 0, rules_not_audited: [] }
  render(
    <ReviewPanel
      review={review}
      reviewError={null}
      tracks={[]}
      busy={false}
      onSeek={() => {}}
      onReview={() => {}}
    />,
  )
}

test("a standing rule's item offers Cut but not Confirm", () => {
  show([item({ item_id: 'rv_rule', rule_id: 'rule_1' })])
  expect(screen.queryByRole('button', { name: /^Confirm/ })).not.toBeInTheDocument()
  expect(screen.getByRole('button', { name: /^Cut 3.0 s/ })).toBeInTheDocument()
  expect(screen.getByText(/standing rule/i)).toBeInTheDocument()
})

test('an explicit mask item still offers Confirm and Cut', () => {
  show([item({})])
  expect(screen.getByRole('button', { name: /^Confirm/ })).toBeInTheDocument()
  expect(screen.getByRole('button', { name: /^Cut/ })).toBeInTheDocument()
})

test('review items keep tenths, so "Cut 1.8 s" never sits next to "0:00–0:01" (bug D)', () => {
  show([item({ start: 0, end: 1.8 })])
  expect(screen.getByText('0:00–0:01.8')).toBeInTheDocument()
  expect(screen.getByRole('button', { name: /^Go to 0:00: .*0:00–0:01.8/ })).toBeInTheDocument()
})

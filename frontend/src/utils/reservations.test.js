import { describe, expect, it } from 'vitest'
import { reservationLabel, reservationNotesText } from './reservations'

describe('reservationLabel', () => {
  it("says None listed for resorts that aren't on Indy's list", () => {
    expect(reservationLabel('Not Required')).toBe('None listed')
    expect(reservationLabel(null)).toBe('None listed')
  })

  it('spells out select dates and passes other statuses through', () => {
    expect(reservationLabel('Select Dates')).toBe('Required on select dates')
    expect(reservationLabel('Required')).toBe('Required')
    expect(reservationLabel('Optional')).toBe('Optional')
  })
})

describe('reservationNotesText', () => {
  it('joins the JSON list for the table and CSV', () => {
    expect(reservationNotesText('["12/26 - 1/3", "Link coming soon."]')).toBe('12/26 - 1/3; Link coming soon.')
  })

  it('is empty when there are no notes', () => {
    expect(reservationNotesText('[]')).toBe('')
    expect(reservationNotesText(null)).toBe('')
  })
})

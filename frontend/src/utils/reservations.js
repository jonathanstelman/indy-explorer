import { parseNotes } from './blackout'

// The API's "Not Required" only means Indy doesn't list a requirement, so don't claim more.
const LABELS = {
  'Not Required': 'None listed',
  'Select Dates': 'Required on select dates',
}

export function reservationLabel(status) {
  return LABELS[status] ?? status ?? 'None listed'
}

// Notes are stored as a JSON list string; the table and CSV show them on one line.
export function reservationNotesText(json) {
  return parseNotes(json).join('; ')
}

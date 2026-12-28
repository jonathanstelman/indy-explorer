import { DatePicker, Typography } from 'antd'
import dayjs from 'dayjs'
import { useFilters } from '@/hooks/useFilters'
import { FeatureToggle } from '@/components/filters/FeatureFilters'
import BlackoutSeasonNotice from '@/components/common/BlackoutSeasonNotice'
import { BLACKOUT_SEASON } from '@/utils/blackout'

const { Text } = Typography

// The indent is what ties controls to their heading.
function FilterGroup({ title, children }) {
  return (
    <div role="group" aria-label={title} style={{ marginTop: 8 }}>
      <Text strong style={{ display: 'block', fontSize: 14, lineHeight: 1.2, marginBottom: 12 }}>{title}</Text>
      <div style={{ paddingLeft: 12, display: 'flex', flexDirection: 'column', gap: 12 }}>{children}</div>
    </div>
  )
}

function BlackoutRangePicker({ label, fromKey, toKey }) {
  const { filters, setFilters } = useFilters()
  const from = filters[fromKey]
  const to = filters[toKey]
  const value = from && to ? [dayjs(from), dayjs(to)] : null

  function onChange(_, [fromStr, toStr]) {
    setFilters({
      [fromKey]: fromStr || null,
      [toKey]: toStr || null,
    })
  }

  return (
    <div>
      <Text style={{ fontSize: 12, display: 'block', marginBottom: 4 }}>{label}</Text>
      <DatePicker.RangePicker
        value={value}
        onChange={onChange}
        format="YYYY-MM-DD"
        style={{ width: '100%' }}
        // 12px so both full dates fit inside an indented FilterGroup
        styles={{ input: { fontSize: 12 } }}
      />
    </div>
  )
}

export default function BlackoutDateFilters() {
  return (
    <div style={{ display: 'flex', flexDirection: 'column', gap: 12 }}>
      <BlackoutSeasonNotice notice={BLACKOUT_SEASON.planningNotice} />
      <FilterGroup title="Reservations">
        <FeatureToggle label="Required" filterKey="reservation_required" />
      </FilterGroup>
      <FilterGroup title="Lift Ticket">
        <FeatureToggle label="Blackout dates" filterKey="has_blackouts" />
        <BlackoutRangePicker
          label="Available on"
          fromKey="blackout_date_from"
          toKey="blackout_date_to"
        />
      </FilterGroup>
      <FilterGroup title="Learn to Turn">
        <FeatureToggle label="Offered" filterKey="ltt_available" />
        <BlackoutRangePicker
          label="Available on"
          fromKey="ltt_date_from"
          toKey="ltt_date_to"
        />
      </FilterGroup>
    </div>
  )
}

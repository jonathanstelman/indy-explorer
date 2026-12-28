import { Typography } from 'antd'
import { BLACKOUT_SEASON } from '@/utils/blackout'

const { Text, Link } = Typography

export default function BlackoutSeasonNotice({ notice = BLACKOUT_SEASON.notice, style }) {
  return (
    <Text type="secondary" style={{ fontSize: 11, ...style }}>
      {notice} check{' '}
      <Link href={BLACKOUT_SEASON.link.url} target="_blank" rel="noopener noreferrer" style={{ fontSize: 11 }}>
        {BLACKOUT_SEASON.link.text}
      </Link>{' '}
      before you go.
    </Text>
  )
}

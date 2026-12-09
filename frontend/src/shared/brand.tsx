import { SparkIcon } from './icons'

/**
 * Sakk's mark: two overlapping seals on an ember square, one solid, one open: the maker and the checker,
 * the two signatures every payment needs. The same drawing is public/favicon.svg and public/app-icon.svg.
 */
export function SakkMark({ size = 30 }: { size?: number }) {
  return (
    <svg className="sakk-mark" width={size} height={size} viewBox="0 0 32 32" aria-hidden="true">
      <rect width="32" height="32" rx="9" fill="#F75D00" />
      <circle cx="12.5" cy="16" r="6" fill="#1B1A18" />
      <circle cx="19.5" cy="16" r="5" fill="none" stroke="#1B1A18" strokeWidth="2.2" />
    </svg>
  )
}

export function Logo({ name }: { name: string }) {
  return (
    <span className="logo">
      <SakkMark />
      <span className="logo__word">{name}</span>
      <span className="logo__latin" lang="en">Sakk</span>
    </span>
  )
}

/** The assistant's avatar: an indigo tile with the spark. */
export function AssistantAvatar({ size = 34 }: { size?: number }) {
  return (
    <span className="assistant-avatar" style={{ inlineSize: size, blockSize: size }} aria-hidden="true">
      <SparkIcon size={Math.round(size * 0.53)} />
    </span>
  )
}

const HUES = ['indigo', 'emerald', 'sky', 'violet', 'saffron', 'brand'] as const

function hueOf(seed: string) {
  let h = 0
  for (const ch of seed) h = (h * 31 + ch.charCodeAt(0)) >>> 0
  return HUES[h % HUES.length]
}

export function initials(name: string) {
  return name
    .trim()
    .split(/\s+/)
    .map((part) => part.charAt(0))
    .slice(0, 2)
    .join('')
    .toUpperCase()
}

/**
 * People and vendors get a monogram on one of the palette's tints, picked from the name so the same person always
 * has the same colour. `solid` is the signed-in user (ink background).
 */
export function Avatar({ name, size = 32, solid = false, square = false }: { name: string; size?: number; solid?: boolean; square?: boolean }) {
  const cls = ['avatar', solid ? 'avatar--solid' : `avatar--${hueOf(name)}`, square && 'avatar--square'].filter(Boolean).join(' ')
  return (
    <span className={cls} style={{ inlineSize: size, blockSize: size, fontSize: Math.round(size * 0.38) }} aria-hidden="true">
      {initials(name) || '·'}
    </span>
  )
}

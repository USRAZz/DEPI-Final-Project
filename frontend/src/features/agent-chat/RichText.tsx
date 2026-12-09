// The assistant answers in light Markdown (**bold**, numbered and bulleted lists) and sometimes names the
// system's codes (BANK_ACCOUNT_MISMATCH, FLAGGED). This shows the Markdown as formatting and the codes in words,
// so the answer reads like a person wrote it for the user, not for a developer.
import { Fragment, type ReactNode } from 'react'
import { useShellT, useT } from '../../app/i18n'
import payAr from '../payments/locales/ar.json'
import payEn from '../payments/locales/en.json'

const payMessages = { ar: payAr, en: payEn }
const CODE = /[A-Z][A-Z0-9]*(?:[_-][A-Z0-9]+)+|FLAGGED|VALIDATED|REJECTED/g

/** A code in the user's words, or null when the app has no words for it. */
export function useCodeLabel() {
  const shell = useShellT()
  const pay = useT(payMessages)
  return (code: string): string | null => {
    for (const [t, key] of [
      [pay, `risk.reasons.${code}`],
      [shell, `issue.${code}`],
      [shell, `status.${code}`],
    ] as const) {
      const label = t(key, { defaultValue: '' })
      if (label) return label
    }
    return null
  }
}

/**
 * Codes in words: "(CODE)" after words that already say it is dropped, "**CODE**" or a bare CODE becomes its
 * label. Codes the app does not know stay as they are.
 */
export function useHumanize() {
  const label = useCodeLabel()
  return (text: string) =>
    text
      .replace(/\s*\(\s*\**([A-Z][A-Z0-9_-]{3,})\**\s*\)/g, (m, code: string) => (label(code) ? '' : m))
      .replace(/\*{1,2}([A-Z][A-Z0-9_-]{3,})\*{1,2}/g, (m, code: string) => label(code) ?? m)
      .replace(CODE, (m) => label(m) ?? m)
}

function Inline({ text }: { text: string }) {
  // **bold**; single * left over from code emphasis is dropped
  const parts = text.split(/(\*\*[^*]+\*\*)/g)
  return (
    <>
      {parts.map((p, i) =>
        p.startsWith('**') && p.endsWith('**') && p.length > 4 ? (
          <strong key={i}>{p.slice(2, -2)}</strong>
        ) : (
          <Fragment key={i}>{p.replace(/(^|\s)\*(?=\S)|(?<=\S)\*(?=\s|$|[.,،:؛])/g, '$1')}</Fragment>
        ),
      )}
    </>
  )
}

type Block = { kind: 'p' | 'ul' | 'ol'; lines: string[] }

export function RichText({ text }: { text: string }) {
  const humanize = useHumanize()
  const blocks: Block[] = []
  for (const raw of humanize(text).split('\n')) {
    const line = raw.trim()
    if (!line) {
      blocks.push({ kind: 'p', lines: [] }) // a blank line ends a list or paragraph
      continue
    }
    const ol = line.match(/^\d+[.)]\s+(.*)$/)
    const ul = line.match(/^[-*•]\s+(.*)$/)
    const kind: Block['kind'] = ol ? 'ol' : ul ? 'ul' : 'p'
    const content = ol ? ol[1] : ul ? ul[1] : line
    const last = blocks[blocks.length - 1]
    if (last && last.kind === kind && (kind !== 'p' || last.lines.length > 0)) last.lines.push(content)
    else blocks.push({ kind, lines: [content] })
  }
  const out: ReactNode[] = []
  blocks.forEach((b, i) => {
    if (!b.lines.length) return
    if (b.kind === 'p') out.push(<p key={i} dir="auto">{b.lines.map((l, j) => <Fragment key={j}>{j > 0 && <br />}<Inline text={l} /></Fragment>)}</p>)
    else {
      const List = b.kind === 'ol' ? 'ol' : 'ul'
      out.push(<List key={i} className="rich__list">{b.lines.map((l, j) => <li key={j} dir="auto"><Inline text={l} /></li>)}</List>)
    }
  })
  return <div className="rich">{out}</div>
}

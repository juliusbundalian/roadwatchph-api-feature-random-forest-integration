import { useState } from 'react'
import { cn } from '@/lib/utils'

interface Props {
  src: string | null
  severity?: string
  alt: string
  className?: string
}

const severityColors: Record<string, { bg: string; fg: string }> = {
  severe: { bg: '#fef2f2', fg: '#ef4444' },
  moderate: { bg: '#fffbeb', fg: '#f59e0b' },
  minor: { bg: '#f0fdf4', fg: '#22c55e' },
}

function PotholeSvg({ className, fg }: { className?: string; fg: string }) {
  return (
    <svg viewBox="0 0 100 100" className={cn('size-12 opacity-60', className)} fill="none">
      <ellipse cx="50" cy="55" rx="28" ry="14" fill={fg} opacity="0.3" />
      <path d="M22 55 Q50 30 78 55" stroke={fg} strokeWidth="3" strokeLinecap="round" />
      <path d="M28 55 Q50 40 72 55" stroke={fg} strokeWidth="2" strokeLinecap="round" opacity="0.6" />
      <circle cx="50" cy="58" r="5" fill={fg} opacity="0.5" />
      <line x1="15" y1="65" x2="85" y2="65" stroke={fg} strokeWidth="1.5" strokeDasharray="4 3" opacity="0.4" />
    </svg>
  )
}

export function PlaceholderImage({ src, severity, alt, className }: Props) {
  const [errored, setErrored] = useState(false)
  const color = severity ? severityColors[severity] : null
  const bg = color?.bg ?? '#f4f4f5'
  const fg = color?.fg ?? '#a1a1aa'

  if (src && src.startsWith('http') && !errored) {
    return (
      <img
        src={src}
        alt={alt}
        className={cn('object-cover', className)}
        onError={() => setErrored(true)}
      />
    )
  }

  return (
    <div
      className={cn('flex items-center justify-center', className)}
      style={{ backgroundColor: bg }}
    >
      <PotholeSvg fg={fg} />
    </div>
  )
}

import { describe, expect, it } from 'vitest'
import { readSiteConfig } from '@/lib/site-config'

describe('installation site configuration', () => {
  it('keeps optional links disabled without installer configuration', () => {
    expect(readSiteConfig()).toEqual({
      internalDomain: 'gyulab.internal',
      developerHost: '',
      showcaseHost: '',
      homeLabel: '',
      homeUrl: '',
    })
  })

  it('uses the installer hosts and can disable optional links', () => {
    expect(readSiteConfig({
      internalDomain: 'lab.example.org',
      developerHost: 'dev.example.org',
      showcaseHost: '',
      homeLabel: '',
      homeUrl: '',
    })).toEqual({
      internalDomain: 'lab.example.org',
      developerHost: 'dev.example.org',
      showcaseHost: '',
      homeLabel: '',
      homeUrl: '',
    })
  })

  it('rejects invalid hosts and unsafe home URLs', () => {
    const result = readSiteConfig({
      internalDomain: 'bad domain',
      developerHost: 'bad host',
      showcaseHost: 'lab.example.org/path',
      homeLabel: 'Example',
      homeUrl: 'https://user:password@example.org/',
    })
    expect(result.developerHost).toBe('')
    expect(result.internalDomain).toBe('')
    expect(result.showcaseHost).toBe('')
    expect(result.homeUrl).toBe('')
  })

  it('does not crash on malformed runtime configuration', () => {
    const result = readSiteConfig({
      internalDomain: 42,
      developerHost: 42,
      showcaseHost: null,
      homeLabel: 1,
      homeUrl: false,
    } as unknown as Parameters<typeof readSiteConfig>[0])
    expect(result).toEqual({ internalDomain: '', developerHost: '', showcaseHost: '', homeLabel: '', homeUrl: '' })
  })
})

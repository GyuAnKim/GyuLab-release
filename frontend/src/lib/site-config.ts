export interface SiteConfigInput {
  internalDomain?: string
  developerHost?: string
  showcaseHost?: string
  homeLabel?: string
  homeUrl?: string
}

declare global {
  interface Window {
    __GYULAB_SITE_CONFIG__?: SiteConfigInput
  }
}

const HOST = /^(?=.{1,253}$)[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?(?:\.[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?)+$/

function validHost(value: unknown, fallback: string): string {
  if (value === undefined) return fallback
  if (typeof value !== 'string') return ''
  const host = value.trim().toLowerCase()
  return host === '' || HOST.test(host) ? host : ''
}

function validHomeUrl(value: unknown): string {
  if (typeof value !== 'string') return ''
  if (!value) return ''
  try {
    const url = new URL(value)
    return url.protocol === 'https:' && !url.username && !url.password && HOST.test(url.hostname) ? url.href : ''
  } catch {
    return ''
  }
}

export function readSiteConfig(input?: SiteConfigInput) {
  const homeLabel = input?.homeLabel
  return {
    internalDomain: validHost(input?.internalDomain, 'gyulab.internal'),
    developerHost: validHost(input?.developerHost, ''),
    showcaseHost: validHost(input?.showcaseHost, ''),
    homeLabel: typeof homeLabel === 'string' ? homeLabel.trim().slice(0, 40) : '',
    homeUrl: validHomeUrl(input?.homeUrl),
  }
}

export const siteConfig = readSiteConfig(window.__GYULAB_SITE_CONFIG__)

export function isDeveloperPortal(): boolean {
  return Boolean(siteConfig.developerHost && window.location.hostname === siteConfig.developerHost)
}

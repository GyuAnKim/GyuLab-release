import type { DatabaseEngine } from '@/types/domain'
import { siteConfig } from '@/lib/site-config'

export interface DbAdminTool {
  engine: DatabaseEngine
  label: string
  url: string
  description: string
}

/**
 * Default internal web admin URLs behind Tailscale + Nginx + Root CA HTTPS.
 * The internal domain is supplied by the installation's runtime site configuration.
 */
export const DB_ADMIN_TOOLS: Record<DatabaseEngine, DbAdminTool> = {
  postgres: {
    engine: 'postgres',
    label: 'pgAdmin',
    url: `https://pgadmin.${siteConfig.internalDomain}`,
    description: 'Internal PostgreSQL web console (Tailscale HTTPS)',
  },
  mysql: {
    engine: 'mysql',
    label: 'phpMyAdmin',
    url: `https://phpmyadmin.${siteConfig.internalDomain}`,
    description: 'Internal MySQL web console (Tailscale HTTPS)',
  },
  mongodb: {
    engine: 'mongodb',
    label: 'Mongo Express',
    url: `https://mongo-express.${siteConfig.internalDomain}`,
    description: 'Internal MongoDB web console (Tailscale HTTPS)',
  },
}

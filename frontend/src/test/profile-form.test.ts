import { describe, expect, it } from 'vitest'
import {
  applyDatabaseMode,
  applyTarget,
  describeDatabase,
  draftFromProfile,
  emptyDraft,
  toPayload,
  validateDraft,
} from '@/features/projects/profile-form'
import type { DeploymentProfile } from '@/types/profiles'

const profile: DeploymentProfile = {
  id: 'prof_0123456789abcdef',
  projectId: '1',
  projectName: 'demo',
  name: 'Home Server',
  description: '',
  isDefault: true,
  requiresApproval: true,
  runtimeProject: null,
  provisionable: false,
  publicUrl: null,
  publicProvider: null,
  managedFields: ['domain'],
  targetType: 'gyulab_public',
  targetRef: '',
  environment: 'production',
  repoUrl: 'https://github.com/o/r',
  branch: 'main',
  appPath: '.',
  runtime: 'docker',
  deployDir: '',
  database: { mode: 'isolated', engines: ['postgres'], host: '', port: null, name: '' },
  domain: 'demo.gyulab.internal',
  accessMode: 'public',
  status: 'running',
  currentVersion: 'v1',
  deployedCommit: '',
  deployedAt: null,
  createdBy: 'system',
  createdAt: '2026-01-01T00:00:00Z',
  updatedAt: '2026-01-01T00:00:00Z',
  envVars: [],
}

describe('profile form helpers', () => {
  it('uses sensible defaults per target', () => {
    expect(emptyDraft('demo').environment).toBe('development')
    const cloud = emptyDraft('demo', 'personal_cloud')
    expect(cloud).toMatchObject({ environment: 'production', runtime: 'docker', deployDir: '/opt/gyulab/demo' })
    expect(emptyDraft('demo', 'school_server')).toMatchObject({ runtime: 'static', deployDir: 'public_html/demo' })
  })

  it('resets target-dependent fields when the target changes', () => {
    const cloud = applyTarget(emptyDraft('demo'), 'demo', 'personal_cloud')
    expect(cloud.deployDir).toBe('/opt/gyulab/demo')
    const school = applyDatabaseMode(applyTarget(cloud, 'demo', 'school_server'), 'isolated')
    expect(applyTarget(school, 'demo', 'school_server').database.mode).toBe('none')
    const internal = applyTarget(cloud, 'demo', 'gyulab_public')
    expect(internal).toMatchObject({ deployDir: '', accessMode: 'invite_only', runtime: 'docker' })
  })

  it('validates required external fields', () => {
    const draft = { ...emptyDraft('demo', 'personal_cloud'), name: 'Cloud', deployDir: '' }
    expect(validateDraft(draft, false)).toMatch(/Deploy directory/)
    expect(validateDraft({ ...draft, name: ' ' }, false)).toMatch(/name/)
    const external = applyDatabaseMode({ ...draft, deployDir: '/srv/x' }, 'external')
    expect(validateDraft(external, false)).toMatch(/exactly one/)
    expect(validateDraft({ ...external, database: { ...external.database, engines: ['mysql'], host: 'db', name: 'n' } }, false)).toBeNull()
  })

  it('only sends metadata for the default profile', () => {
    const draft = { ...draftFromProfile(profile), name: ' Prod ', description: ' note ' }
    expect(toPayload(draft, true)).toEqual({ name: 'Prod', description: 'note', environment: 'production', requiresApproval: true })
  })

  it('normalizes payloads for external targets', () => {
    const draft = { ...emptyDraft('demo', 'school_server'), name: 'School', domain: ' Demo.Example.EDU ', repoUrl: '', branch: 'dev', appPath: 'frontend/dist' }
    const payload = toPayload(draft, false)
    expect(payload).toMatchObject({ domain: 'demo.example.edu', branch: 'main', appPath: 'frontend/dist', deployDir: 'public_html/demo' })
    expect(toPayload(emptyDraft('demo'), false).deployDir).toBe('')
  })

  it('describes database configuration', () => {
    expect(describeDatabase({ mode: 'none', engines: [], host: '', port: null, name: '' })).toBe('No database')
    expect(describeDatabase(profile.database)).toBe('Isolated · postgres')
    expect(describeDatabase({ mode: 'external', engines: ['mysql'], host: 'db.x', port: 3306, name: 'n' })).toBe('External · mysql @ db.x')
  })
})

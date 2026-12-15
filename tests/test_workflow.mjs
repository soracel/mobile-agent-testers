// Offline integration test. Install the optional test dependencies once with
// npm install --prefix tests --no-save --no-package-lock --ignore-scripts @actions/expressions@0.3.62 yaml@2.9.1
// Then run node tests/test_workflow.mjs from the repo root.
import assert from 'node:assert/strict'
import { spawnSync } from 'node:child_process'
import { mkdtempSync, readFileSync, rmSync, writeFileSync } from 'node:fs'
import { tmpdir } from 'node:os'
import { join } from 'node:path'
import { data, Evaluator, Lexer, Parser } from '@actions/expressions'
import { parse } from 'yaml'

const workflow = parse(readFileSync('.github/workflows/agent-testers.yml', 'utf8'))
const jobs = workflow.jobs
const fields = workflow.on.workflow_dispatch.inputs
assert.equal(Object.keys(fields).length, 25)
const defaults = Object.fromEntries(Object.entries(fields).map(([key, input]) => [key, input.default]))
const secrets = { CLAUDE_CODE_OAUTH_TOKEN: 'oauth', ANTHROPIC_API_KEY: 'api', LLM_API_KEY: 'provider' }

// Run only the planning commands after checkout and results-key setup.
// Evaluate the downstream conditions and environment with GitHub's expression library.
function dispatch(overrides) {
  const inputs = { ...defaults, ...overrides }
  const steps = {}
  const needs = {}
  function evaluate(source) {
    const context = { inputs, steps, needs, secrets }
    const expression = source.startsWith('${{') ? source.slice(3, -2) : source
    const tokens = new Lexer(expression).lex().tokens
    const tree = new Parser(tokens, Object.keys(context), []).parse()
    return new Evaluator(tree, JSON.parse(JSON.stringify(context), data.reviver)).evaluate().coerceString()
  }
  const resolve = obj => Object.fromEntries(Object.entries(obj || {}).map(([k, v]) => [k, evaluate(v)]))
  const enabled = item => !item.if || evaluate(item.if) === 'true'
  const temp = mkdtempSync(join(tmpdir(), 'plan-'))
  const output = join(temp, 'outputs')
  let error = ''
  try {
    for (const step of jobs.plan.steps) {
      if (!step.run || step.name === 'Check setup' || !enabled(step)) continue
      writeFileSync(output, '')
      const run = spawnSync('bash', ['-e', '-c', step.run], {
        encoding: 'utf8', env: { PATH: process.env.PATH, GITHUB_OUTPUT: output, ...resolve(step.env) }
      })
      if (run.status !== 0 && !step['continue-on-error']) {
        error = run.stdout + run.stderr
        assert.ok(error, 'Planning failed without a diagnostic')
        break
      }
      const outputs = {}
      for (const line of readFileSync(output, 'utf8').trimEnd().split('\n')) {
        const i = line.indexOf('=')
        if (i > 0) outputs[line.slice(0, i)] = line.slice(i + 1)
      }
      if (step.id) steps[step.id] = { outputs }
    }
  } finally {
    rmSync(temp, { recursive: true })
  }
  needs.plan = { result: error ? 'failure' : 'success', outputs: resolve(jobs.plan.outputs) }
  const started = []
  for (const name of ['build-android', 'build-ios', 'android', 'ios', 'web']) {
    const job = jobs[name]
    const ready = [job.needs ?? []].flat().every(dep => needs[dep]?.result === 'success')
    const runs = enabled(job) && ready
    needs[name] = { result: runs ? 'success' : 'skipped' }
    if (runs) started.push(name)
  }
  if (!started.includes('android')) return { error, started }
  const android = jobs.android.steps
  const env = android.find(step => step.env?.MODEL && enabled(step)).env
  return {
    error, started, model: evaluate(env.MODEL), repair: evaluate(env.REPAIR),
    keys: Object.keys(secrets).map(key => evaluate(env[key])).filter(Boolean),
    installsClaude: android.some(step => step.run?.includes('@anthropic-ai/claude-code') && enabled(step))
  }
}

const mobile = ['build-android', 'build-ios', 'android', 'ios']
const normal = dispatch({})
assert.deepEqual(normal.started, mobile)
assert.equal(normal.model, 'sonnet')
assert.ok(normal.installsClaude)
const provider = dispatch({ model: 'provider/V:2', llm_base_url: 'https://example.org' })
assert.equal(provider.model, 'provider/V:2')
const repair = dispatch({ replay_traces: 'traces/demo-app', repair: '3, public' })
assert.equal(repair.repair, '3, public')
assert.ok(repair.installsClaude)

for (const [inputs, message] of [
  [{ model: 'codex:' }, /codex:<model-id>/],
  [{ web_personas: 'tom', web_url: 'https://example.org' }, /web_personas/],
  [{ map: 'robot+agent' }, /set map/],
  [{ replay_traces: 'traces/demo-app', repair: '3, public' }, /clear repair/],
  [{ brief: 'briefs/map.md' }, /change brief/],
  [{ llm_base_url: 'https://example.org' }, /clear llm_base_url/],
  [{}, /Codex missions are not available/],
  [{ ios_personas: 'none' }, /Codex missions are not available/],
  [{ map: 'robot' }, /Codex missions are not available/],
]) {
  const plan = dispatch({ model: 'codex:Example', ...inputs })
  assert.match(plan.error, message)
  assert.deepEqual(plan.started, [])
}

for (const mode of [{ map: 'robot' }, { map: 'changes' }, { replay_traces: 'traces/demo-app', repair: '0' }]) {
  const plan = dispatch({ ...mode, ios_personas: 'none', model: 'codex:Example' })
  assert.deepEqual(plan.started, ['build-android', 'android'])
  assert.equal(plan.installsClaude, false)
  assert.deepEqual(plan.keys, [])
  assert.equal(plan.model, '')
  assert.equal(plan.repair, '')
}
const mixed = dispatch({ map: 'robot' })
assert.deepEqual(mixed.started, mobile)
assert.deepEqual(mixed.keys, [])
assert.equal(mixed.installsClaude, false)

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
const secrets = {
  CLAUDE_CODE_OAUTH_TOKEN: 'private-oauth', ANTHROPIC_API_KEY: 'private-api',
  LLM_API_KEY: 'private-provider', OPENAI_API_KEY: 'private-key'
}

// Observe package selection without installing anything or reaching a registry.
function installedPackages(steps) {
  const packages = []
  for (const step of steps.filter(step => step.name?.startsWith('Install '))) {
    const record = 'npm() { for arg; do case "$arg" in @*) echo "$arg" ;; esac; done; }'
    const result = spawnSync('bash', ['-e', '-c', record + '\n' + step.run], { encoding: 'utf8', env: {} })
    assert.equal(result.status, 0, result.stderr)
    packages.push(...result.stdout.trim().split('\n').filter(Boolean))
  }
  return packages
}

// Run the planning commands after checkout and results-key setup.
// Evaluate the downstream conditions and environment with GitHub's expression library.
function dispatch(overrides, vars = {}, credentials = secrets) {
  let matrix, env
  const inputs = { ...defaults, ...overrides }
  const steps = {}
  const needs = {}
  function evaluate(source) {
    const context = { inputs, steps, needs, secrets: credentials, vars, matrix, env, github: {} }
    const expression = source.startsWith('${{') ? source.slice(3, -2) : source
    const tokens = new Lexer(expression.replaceAll('always()', 'true')).lex().tokens
    const tree = new Parser(tokens, Object.keys(context), []).parse()
    return new Evaluator(tree, JSON.parse(JSON.stringify(context), data.reviver)).evaluate().coerceString()
  }
  const expand = value => value.replace(/\$\{\{.*?\}\}/g, evaluate)
  const resolve = obj => Object.fromEntries(Object.entries(obj || {}).map(([k, v]) => [k, expand(v)]))
  const credentialValues = obj => Object.values(obj).filter(v => v && Object.values(credentials).includes(v))
  const enabled = item => !item.if || evaluate(item.if) === 'true'
  const temp = mkdtempSync(join(tmpdir(), 'plan-'))
  const output = join(temp, 'outputs')
  let error = ''
  try {
    for (const step of jobs.plan.steps) {
      if (!step.run || step.name === 'Check setup' || !enabled(step)) continue
      assert.deepEqual(credentialValues(resolve(step.env)), [])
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
    if (runs && name.startsWith('build-')) {
      assert.deepEqual(credentialValues(resolve(job.env)), [])
      for (const step of job.steps) assert.deepEqual(credentialValues(resolve(step.env)), [])
    }
  }
  const testers = {}
  for (const platform of ['android', 'ios']) {
    if (!started.includes(platform)) continue
    const job = jobs[platform]
    env = resolve(job.env)
    for (matrix of JSON.parse(needs.plan.outputs[platform])) {
      steps.profile = { outputs: { profile: matrix.profile } }
      const active = job.steps.filter(enabled)
      const agent = active.find(step => step.env?.MODEL)
      const bug = active.find(step => step.name === 'Bug report to reproduce')
      const boot = active.find(step => step.id === 'emulator')
      if (platform === 'android') {
        assert.ok(boot && active.indexOf(boot) < active.indexOf(agent), 'boot before the credentialed command')
      }
      const encrypt = active.find(step => step.name === 'Encrypt results')
      const upload = active.find(step => step.uses?.startsWith('actions/upload-artifact') && step.with.name.startsWith('results-'))
      assert.deepEqual(credentialValues(env), [])
      for (const step of active) {
        if (step !== agent)
          assert.deepEqual(credentialValues(resolve(step.env)), [], step.name)
      }
      testers[matrix.persona] = {
        bug: bug && { env: resolve(bug.env), run: expand(bug.run) },
        boot: boot && { env: { ...env, ...resolve(boot.env) }, run: boot.run },
        keys: credentialValues(resolve(agent.env)),
        encrypt: expand(encrypt.run), artifact: expand(upload.with.name), path: expand(upload.with.path),
        env: { ...env, ...resolve(agent.env) },
        run: agent.run,
        installs: installedPackages(active)
      }
    }
  }
  return { error, started, testers }
}

// Pass the evaluated steps to the offline device and collection fixtures.
if (process.argv[2] === '--dispatch') {
  const { inputs, vars, credentials } = JSON.parse(readFileSync(0, 'utf8'))
  console.log(JSON.stringify(dispatch(inputs, vars, credentials)))
} else {
  checkSelections()
}

function checkSelections() {
  const mobile = ['build-android', 'build-ios', 'android', 'ios']
  const normal = dispatch({})
  assert.deepEqual(normal.started, mobile)
  for (const tester of Object.values(normal.testers)) {
    assert.equal(tester.env.MODEL, 'sonnet')
    assert.deepEqual(tester.installs, ['@anthropic-ai/claude-code'])
    assert.deepEqual(tester.keys, ['private-oauth', 'private-api'])
  }
  const provider = dispatch({ model: 'provider/V:2', llm_base_url: 'https://example.org' })
  assert.equal(provider.testers.anna.env.MODEL, 'provider/V:2')
  for (const tester of Object.values(provider.testers)) assert.deepEqual(tester.keys, ['private-provider'])
  const repair = dispatch({ replay_traces: 'traces/demo-app', repair: '3, public' })
  assert.equal(repair.testers.anna.env.REPAIR, '3, public')
  assert.equal(repair.testers.anna.installs.length, 1)

  const codex = dispatch({ model: 'codex:gpt-5.5' })
  assert.deepEqual(codex.started, mobile, codex.error)
  assert.deepEqual(Object.keys(codex.testers), ['anna', 'malik', 'clara', 'jonas'])
  for (const tester of Object.values(codex.testers)) {
    assert.deepEqual(tester.keys, ['private-key'])
    assert.equal(tester.env.AGENT, 'codex')
    assert.equal(tester.env.MODEL, 'gpt-5.5')
    assert.equal(tester.env.CODEX_MAX_ACTIONS, '40')
    assert.equal(tester.env.CODEX_TIMEOUT_MINUTES, '20')
    assert.deepEqual(tester.installs, ['@openai/codex@0.177.1'])
  }

  for (const [inputs, brief] of [
    [{ brief: 'briefs/improve.md' }, 'briefs/improve.md'],
    [{ brief: 'briefs/ankidroid.md' }, 'briefs/ankidroid.md'],
    [{ bug_report: 'private bug' }, 'briefs/reproduce.md'],
    [{ brief: './AGENT_BRIEF.md', bug_report: 'private bug' }, 'briefs/reproduce.md'],
    [{ brief: 'briefs/reproduce.md', bug_report: 'owner/repo#123' }, 'briefs/reproduce.md']
  ]) {
    const plan = dispatch({ model: 'codex:gpt-5.5', ...inputs })
    assert.deepEqual(plan.started, mobile, plan.error)
    for (const tester of Object.values(plan.testers)) {
      assert.equal(tester.env.BRIEF, brief)
      assert.equal(tester.env.AGENT, 'codex')
      assert.deepEqual(tester.keys, ['private-key'])
    }
  }

  const limits = { CODEX_MAX_ACTIONS: '1', CODEX_TIMEOUT_MINUTES: '7' }
  for (const { env } of Object.values(dispatch({ model: 'codex:gpt-5.5' }, limits).testers)) {
    assert.equal(env.CODEX_MAX_ACTIONS, '1')
    assert.equal(env.CODEX_TIMEOUT_MINUTES, '7')
  }
  for (const [name, value] of [['CODEX_MAX_ACTIONS', '0'], ['CODEX_TIMEOUT_MINUTES', '1.5'],
    ['CODEX_MAX_ACTIONS', '2\nagent=claude'], ['CODEX_TIMEOUT_MINUTES', '359']]) {
    const plan = dispatch({ model: 'codex:gpt-5.5', map: 'robot' }, { [name]: value })
    assert.deepEqual(plan.started, [])
    assert.ok(plan.error.includes(name))
  }

  for (const [inputs, message] of [
    [{ model: 'codex:' }, /codex:<model-id>/],
    [{ web_personas: 'tom', web_url: 'https://example.org' }, /web_personas/],
    [{ map: 'robot+agent' }, /set map/],
    [{ replay_traces: 'traces/demo-app', repair: '3, public' }, /clear repair/],
    [{ brief: 'briefs/map.md' }, /change brief/],
    [{ brief: 'briefs/reproduce.md' }, /bug_report/],
    [{ brief: 'briefs/improve.md', bug_report: 'private bug' }, /clear bug_report/],
    [{ brief: 'briefs/../README.md' }, /brief/],
    [{ llm_base_url: 'https://example.org' }, /clear llm_base_url/],
  ]) {
    const plan = dispatch({ model: 'codex:Example', ...inputs })
    assert.match(plan.error, message)
    assert.deepEqual(plan.started, [])
  }

  for (const mode of [{ map: 'robot' }, { map: 'changes' }, { replay_traces: 'traces/demo-app', repair: '0' }]) {
    const plan = dispatch({ ...mode, ios_personas: 'none', model: 'codex:Example' }, { CODEX_MAX_ACTIONS: '0' })
    assert.deepEqual(plan.started, ['build-android', 'android'])
    const { env, installs } = plan.testers.anna
    assert.deepEqual(installs, [])
    assert.equal(env.MODEL, '')
    assert.equal(env.REPAIR, '')
    assert.deepEqual(plan.testers.anna.keys, [])
  }
  const mixed = dispatch({ model: 'codex:gpt-5.5', map: 'robot' })
  assert.deepEqual(mixed.started, mobile)
  assert.deepEqual(mixed.testers.anna.installs, [])
  assert.deepEqual(mixed.testers.anna.keys, [])
  assert.equal(mixed.testers.clara.env.AGENT, 'codex')
  assert.deepEqual(mixed.testers.clara.keys, ['private-key'])
}

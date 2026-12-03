// The tests of /ccstat's hooks module, src/ccs/stat/claude_command.ts, which Claude Code runs against its own engine.
// tests/stat/test_claude_command.py installs the module into a Claude Code folder of its own, with CCSTAT below as the
// ccs stat it runs, puts this file beside it and runs `claude plugin test` there, where claude is on PATH.
//
// Nothing runs ccs stat. The hooks a test registers sit beneath the module and stand for the engine: they say which
// surfaces draw the session, answer the run of ccs stat with what it printed or refuse it as a ccs stat that cannot
// start, and keep the argv the module asked to run.
import type {
  CommandPresentation, CommandRunInput, On, ProcessRunResult, PromptOrigin, RenderSurface,
} from 'claude-code'
import { type Engine, expect, test } from 'claude-code/testing'

// The ccs stat that tests/stat/test_claude_command.py installs the module with (MODULE_TESTS_CCSTAT there).
const CCSTAT = ['/opt/ccs/bin/python', '-P', '-m', 'ccs', 'stat']
// A terminal of 100 columns: ccs stat gets 94, as the transcript indents the output by 5 and the last one stays free.
const TERMINAL: CommandPresentation = { isFullscreen: false, columns: 100 }
// claude -p: no terminal has measured, and no surface draws the session.
const HEADLESS: CommandPresentation = { isFullscreen: false, columns: 80 }

type Printed = Partial<Pick<ProcessRunResult, 'exitCode' | 'stdout' | 'stderr'>>
type Run = { argv: readonly string[]; timeoutMs: number | undefined }

// A session drawn by `surfaces`, whose ccs stat prints `printed`, or cannot start when `printed` is a string (why).
// Hands back the runs of ccs stat that the module asked for, and /ccstat <args> as the person types it.
async function session($: Engine, on: On, surfaces: readonly RenderSurface[], printed: Printed | string = {}) {
  const runs: Run[] = []
  on('command.register', (_, e) => ({ value: { command: e.name } }))
  on('session.start', (_, e) => ({ cwd: e.cwd }))
  on('session.surfaces', () => ({ value: surfaces }))
  on('process.run', (_, e) => {
    runs.push({ argv: e.argv, timeoutMs: e.init?.timeoutMs })
    if (typeof printed === 'string') return { deny: printed }
    const ran = { exitCode: 0, stdout: '', stderr: '', ...printed }

    return { value: { ...ran, isStdoutTruncated: false, isStderrTruncated: false } }
  })
  const isInteractive = surfaces.length > 0
  await $.session.start({ cwd: '/work', surface: surfaces[0] ?? null, isInteractive })
  const origin: PromptOrigin = isInteractive ? { kind: 'composer' } : { kind: 'sdk' }
  const ccstat = (args: string, presentation = isInteractive ? TERMINAL : HEADLESS) =>
    $.command.run({ command: 'ccstat', args, origin, presentation })

  return { runs, ccstat }
}

test('a session that starts registers /ccstat with its argument hint, and goes on starting', async ($, on) => {
  const registered: unknown[] = []
  on('command.register', (_, e) => {
    registered.push(e)

    return { value: { command: e.name } }
  })
  on('session.start', (_, e) => ({ cwd: e.cwd }))

  expect(await $.session.start({ cwd: '/work', surface: 'terminal', isInteractive: true })).toEqual({ cwd: '/work' })
  expect(registered).toEqual([{
    name: 'ccstat',
    description: 'Statistics of your Claude Code usage from ccs stat; costs no tokens',
    argumentHint: '[command] [flags]',
  }])
})

test("/ccstat runs the installed ccs stat for the transcript's width, in colour, the arguments last", async ($, on) => {
  const { runs, ccstat } = await session($, on, ['terminal'])

  await ccstat('project "my app" --period 7d')

  expect(runs).toEqual([{
    argv: [...CCSTAT, '--width', '94', '--color', 'always', 'project', 'my app', '--period', '7d'],
    timeoutMs: 600_000,
  }])
})

test("the person's own --width and --color come after the module's, so that ccs stat takes theirs", async ($, on) => {
  const { runs, ccstat } = await session($, on, ['terminal'])

  await ccstat('limits --width 60 --color never')

  expect(runs[0]?.argv).toEqual(
    [...CCSTAT, '--width', '94', '--color', 'always', 'limits', '--width', '60', '--color', 'never'])
})

// What the person types after /ccstat, and the arguments ccs stat gets: split at white space, as a shell splits them,
// but not inside "double" or 'single' quotes, which go.
const SPLITS: readonly (readonly [string, readonly string[]])[] = [
  ['', []],
  ['   ', []],
  ['projects', ['projects']],
  [' projects   --period\t7d ', ['projects', '--period', '7d']],
  [`session "my app" 'a b'`, ['session', 'my app', 'a b']],
  [`project "it's mine"`, ['project', "it's mine"]],
  [`project 'say "hi"'`, ['project', 'say "hi"']],
  [`project "" ''`, ['project', '', '']],
]
for (const [typed, words] of SPLITS) {
  test(`the arguments ${JSON.stringify(typed)} reach ccs stat as ${JSON.stringify(words)}`, async ($, on) => {
    const { runs, ccstat } = await session($, on, ['terminal'])

    await ccstat(typed)

    expect(runs[0]?.argv.slice(CCSTAT.length + 4)).toEqual(words)
  })
}

// The terminal's columns, and the width ccs stat draws for: 6 fewer, and 20 at the least.
const WIDTHS: readonly (readonly [number, string])[] = [[100, '94'], [80, '74'], [26, '20'], [12, '20']]
for (const [columns, width] of WIDTHS) {
  test(`a terminal of ${columns} columns has ccs stat draw for ${width}`, async ($, on) => {
    const { runs, ccstat } = await session($, on, ['terminal'])

    await ccstat('', { isFullscreen: false, columns })

    expect(runs[0]?.argv.slice(CCSTAT.length, CCSTAT.length + 2)).toEqual(['--width', width])
  })
}

test('a run that does not say where its answer shows has ccs stat draw for 80 columns less 6', async ($, on) => {
  const { runs } = await session($, on, ['terminal'])
  // The type wants a presentation, which the engine stamps on every run; the module reads it with care all the same.
  const unstamped = { command: 'ccstat', args: '', origin: { kind: 'composer' } } as CommandRunInput

  await $.command.run(unstamped)

  expect(runs[0]?.argv.slice(CCSTAT.length, CCSTAT.length + 2)).toEqual(['--width', '74'])
})

// Where the session draws, and whether ccs stat draws in colour: only on a terminal alone that shows colour, as the
// other surfaces would show the escape codes as they are.
const COLOURS: readonly (readonly [string, readonly RenderSurface[], CommandPresentation, string])[] = [
  ['a terminal alone', ['terminal'], TERMINAL, 'always'],
  ['a terminal that shows no colour', ['terminal'], { ...TERMINAL, isColorless: true }, 'never'],
  ['a terminal with a phone attached', ['terminal', 'mobile'], TERMINAL, 'never'],
  ['the desktop app', ['desktop'], TERMINAL, 'never'],
  ['VS Code', ['vscode'], TERMINAL, 'never'],
  ['nothing, as under claude -p', [], HEADLESS, 'never'],
]
for (const [where, surfaces, presentation, color] of COLOURS) {
  test(`a session drawn by ${where} has ccs stat run with --color ${color}`, async ($, on) => {
    const { runs, ccstat } = await session($, on, surfaces)

    await ccstat('', presentation)

    expect(runs[0]?.argv.slice(CCSTAT.length + 2, CCSTAT.length + 4)).toEqual(['--color', color])
  })
}

// What ccs stat printed, and the fence of the block it is shown in: longer than any run of backticks inside.
const FENCES: readonly (readonly [string, string])[] = [
  ['Projects  $12.40', '```'],
  ['a `title` and ``code``', '```'],
  ['a ``` fence', '````'],
  ['`` and ```` and `', '`````'],
]
for (const [printed, fence] of FENCES) {
  test(`${JSON.stringify(printed)} is shown to the person alone, in a block fenced by ${fence}`, async ($, on) => {
    const { ccstat } = await session($, on, ['terminal'], { stdout: `${printed}\n` })

    expect(await ccstat('')).toEqual({ text: `\n${fence}text\n${printed}\n${fence}`, isTextDisplayOnly: true })
  })
}

test('with no surface to draw it, as under claude -p, the output is plain text', async ($, on) => {
  const { ccstat } = await session($, on, [], { exitCode: 1, stderr: "ccs stat: no project matches 'x'\n" })

  expect(await ccstat('project x')).toEqual({ text: "ccs stat: no project matches 'x'", isTextDisplayOnly: true })
})

test('the output is what ccs stat printed, its standard error after its output, with no blank end', async ($, on) => {
  const { ccstat } = await session($, on, [], { stdout: '\n  Projects  $12.40\n\n', stderr: 'ccs stat: synced\n \n' })

  expect((await ccstat('')).text).toBe('\n  Projects  $12.40\n\nccs stat: synced')
})

// What ccs stat printed, how it exited, and what /ccstat shows when that is nothing.
const SILENT: readonly (readonly [Printed, string])[] = [
  [{ exitCode: 0 }, 'ccs stat printed nothing'],
  [{ exitCode: 0, stdout: '\n\n', stderr: ' \n' }, 'ccs stat printed nothing'],
  [{ exitCode: 3 }, 'ccs stat exited with code 3'],
]
for (const [printed, shown] of SILENT) {
  test(`a ccs stat that prints ${JSON.stringify(printed)} has /ccstat say: ${shown}`, async ($, on) => {
    const { ccstat } = await session($, on, ['terminal'], printed)

    expect(await ccstat('sync')).toEqual({ text: '\n```text\n' + shown + '\n```', isTextDisplayOnly: true })
  })
}

test('a ccs stat that cannot start says why, how to put it right, and how to take /ccstat away', async ($, on) => {
  const { runs, ccstat } = await session($, on, ['terminal'], 'spawn /opt/ccs/bin/python ENOENT')

  const shown = await ccstat('limits')

  expect(runs).toHaveLength(1)
  expect(shown.isTextDisplayOnly).toBe(true)
  expect(shown.text).toMatch(new RegExp([
    '^',
    '```text',
    'could not run /opt/ccs/bin/python -P -m ccs stat: .*spawn /opt/ccs/bin/python ENOENT',
    'If ccs stat has moved, run: ccs stat claude-command install\\. To take /ccstat away, delete /.+/skills/ccstat',
    '```$',
  ].join('\n')))
})

test('the module answers /ccstat itself and leaves every other command to the engine', async ($, on) => {
  const ranByEngine: string[] = []
  on('command.run', (_, e) => {
    ranByEngine.push(e.command)

    return { text: `/${e.command} ran` }
  })
  const { runs, ccstat } = await session($, on, ['terminal'])

  await ccstat('limits')
  const cost = await $.command.run({ command: 'cost', args: '', origin: { kind: 'composer' }, presentation: TERMINAL })

  expect(cost.text).toBe('/cost ran')
  expect(ranByEngine).toEqual(['cost'])
  expect(runs.map(run => run.argv.at(-1))).toEqual(['limits'])
})

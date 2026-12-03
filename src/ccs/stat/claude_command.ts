// Written by `ccs stat claude-command install`; `ccs stat claude-command uninstall` removes it.
//
// /ccstat [command] [flags] runs ccs stat, the statistics of your Claude Code usage, and shows what it prints as the
// command's output, to you alone: the model neither reads it nor writes it out again, so it costs no tokens. ccs stat
// draws for the width of the transcript, in colour when the session draws on a terminal alone, and its output goes
// in a code block, which the transcript's markdown leaves as it is.
import type { Register } from 'claude-code'

// The ccs stat that installed this file: its Python with -P -m ccs stat, so that it runs whatever PATH Claude Code has,
// and no file in the session's folder stands in for a module that ccs stat imports.
const CCSTAT: readonly string[] = ['ccs', 'stat']
// The cells before a command's output in the transcript, and one more: a terminal may wrap in its last column.
const MARGIN = 6
// The terminal's width when the engine does not say, as when another plugin runs the command.
const COLUMNS = 80
// On its first run ccs stat reads every transcript into its archive, which can take a minute.
const TIMEOUT_MS = 600_000

export const register: Register = on => {
  on('session.start', async ($, e, next) => {
    await $.command.register({
      name: 'ccstat',
      description: 'Statistics of your Claude Code usage from ccs stat; costs no tokens',
      argumentHint: '[command] [flags]',
    })

    return next(e)
  })

  on('command.run', { command: 'ccstat' }, async ($, e) => {
    const surfaces = await $.session.surfaces()
    const inColor = surfaces.length === 1 && surfaces[0] === 'terminal' && e.presentation?.isColorless !== true
    const width = Math.max(20, (e.presentation?.columns ?? COLUMNS) - MARGIN)
    const argv = [...CCSTAT, '--width', String(width), '--color', inColor ? 'always' : 'never', ...words(e.args)]
    let text: string
    try {
      const ran = await $.process.run(argv, { timeoutMs: TIMEOUT_MS })
      const printed = (ran.stdout + ran.stderr).trimEnd()
      text = printed || (ran.exitCode === 0 ? 'ccs stat printed nothing' : `ccs stat exited with code ${ran.exitCode}`)
    } catch (error) {
      const why = error instanceof Error ? error.message : String(error)
      text = `could not run ${CCSTAT.join(' ')}: ${why}\n` +
        `If ccs stat has moved, run: ccs stat claude-command install. To take /ccstat away, delete ${$.plugin.root}`
    }

    return { text: surfaces.length > 0 ? fenced(text) : text, isTextDisplayOnly: true }
  })
}

// The arguments as a shell splits them, simply: at spaces, but not inside "double" or 'single' quotes.
function words(args: string): string[] {
  const found = [...args.matchAll(/"([^"]*)"|'([^']*)'|(\S+)/g)]

  return found.map(([, double, single, bare]) => double ?? single ?? bare ?? '')
}

// The text as a code block on lines of its own, below the name the transcript puts before a plugin's output, so
// that markdown changes none of it: a title keeps its `backticks` and *stars*, a table its columns. Marked as text,
// the block keeps ccs stat's own colours, where a block of no language tints the text that ccs stat leaves uncoloured.
// The fence is longer than any run of backticks in the text.
function fenced(text: string): string {
  const longest = Math.max(2, ...(text.match(/`+/g) ?? []).map(run => run.length))
  const fence = '`'.repeat(longest + 1)

  return `\n${fence}text\n${text}\n${fence}`
}

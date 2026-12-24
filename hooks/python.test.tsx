import { expect, test } from 'claude-code/testing'
import type { On } from 'claude-code'

import { missingFrom } from './python'

const PDF = String.raw`D:\Documente firma\Acord nou.pdf`
const SVG = '<svg xmlns="http://www.w3.org/2000/svg" width="10" height="10"></svg>'
const DISK = String.raw`C:\Users\Ana Pop\AppData\Local\Programs\Python\Python312\python.exe`

// Calculatorul contabilului: ce răspunde fiecare Python la probă (undefined = nu există).
type Machine = Record<string, string | undefined>

function stubs(on: On, machine: Machine, runs: string[], spawns: string[]) {
  const ran = (stdout: string, exitCode = 0) => ({ value: { exitCode, stdout, stderr: '', isStdoutTruncated: false, isStderrTruncated: false } })
  on('ui.render', async ($, e) => {
    const { Text } = $.ui.resolve(e)
    return <Text>reply</Text>
  })
  on('env.get', async ($, e) => ({ value: e.name === 'LOCALAPPDATA' ? String.raw`C:\Users\Ana Pop\AppData\Local` : undefined }))
  on('fs.stat', async ($, e) => (e.path === PDF ? { value: { kind: 'file', size: 1, mtimeMs: 0, isLink: false } } : { deny: 'ENOENT' }))
  on('fs.write', async () => ({ value: undefined }))
  on('process.run', async ($, e) => {
    const at = e.argv.findIndex(a => a === '-c' || a.endsWith('fx_sign.py'))
    const exe = e.argv.slice(0, at).join(' ')
    if (e.argv[at] === '-c') {
      const answer = machine[exe]
      if (answer === undefined) return { deny: 'ENOENT' }
      return answer === 'store' ? ran('Python was not found; run without arguments to install from the Microsoft Store', 49) : ran(answer)
    }
    runs.push(exe)
    return ran(JSON.stringify(e.argv[at + 1] === 'render' ? { pages: 1, page: 1, width: 420, height: 594, svg: SVG, signed: false } : { ok: true }))
  })
  on('process.spawn', async function* ($, e) {
    spawns.push(e.argv.slice(0, e.argv.indexOf('-u')).join(' '))
    yield { stream: 'stdout', text: '{"event": "ready", "port": 47811, "token": "tok"}\n' }
    await new Promise(() => {})
    return { value: { code: 0, signal: null } }
  })
  on('mcp.call', async () => ({ value: { content: [{ type: 'text', text: 'Showing the Browser pane.' }], isError: false } }))
}

const card = { plugin: 'pdf-sign', surface: 'desktop', component: 'AssistantMessage', props: { text: `Am pregătit ${PDF}.`, isFirstOfReply: true } } as const

const cases: [string, Machine, string][] = [
  ['python din PATH, cu toate pachetele', { python: 'FX:\r\n', 'py -3.12': 'FX:\r\n' }, 'python'],
  ['python din PATH e altă versiune, fără pachete', { python: 'FX:numpy,pyhanko\r\n', 'py -3.12': 'FX:\r\n' }, 'py -3.12'],
  ['python e scurtătura goală din Microsoft Store', { python: 'store', 'py -3.12': 'FX:\r\n' }, 'py -3.12'],
  ['Python abia instalat, încă nu e în PATH', { [DISK]: 'FX:\r\n' }, DISK],
  ['lipsește doar un pachet neesențial: merge cu ce are', { python: 'FX:pdf2docx\r\n' }, 'python'],
]
for (const [name, machine, want] of cases) {
  test(`Python: ${name}`, async ($, on) => {
    const runs: string[] = []
    const spawns: string[] = []
    stubs(on, machine, runs, spawns)
    const ui = await $.ui.mount(card)
    await ui.press({ key: 'preview-btn-0' })
    expect(await ui.find({ type: 'Svg' })).toBeDefined()
    await ui.press({ key: 'panel-0' })
    expect([...new Set(runs)]).toEqual([want])
    expect(spawns).toEqual([want])
  })
}

test('Python: lipsește, cardul spune ce e de făcut; după instalare merge fără repornire', async ($, on) => {
  const machine: Machine = {}
  const runs: string[] = []
  const spawns: string[] = []
  stubs(on, machine, runs, spawns)
  const ui = await $.ui.mount(card)
  await ui.press({ key: 'panel-0' })
  expect(await ui.find({ type: 'Text', text: /are nevoie de Python 3\.12.*requirements\.txt/ })).toBeDefined()
  expect(spawns).toEqual([])
  machine[DISK] = 'FX:fitz,PIL\r\n'
  await ui.press({ key: 'panel-0' })
  expect(await ui.find({ type: 'Text', text: /Lipsesc pachetele Python.*requirements\.txt/ })).toBeDefined()
  machine[DISK] = 'FX:\r\n'
  await ui.press({ key: 'panel-0' })
  expect(spawns).toEqual([DISK])
})

test('Python: răspunsul probei', () => {
  expect(missingFrom('FX:\r\n')).toEqual([])
  expect(missingFrom('ceva\nFX:numpy,requests\n')).toEqual(['numpy', 'requests'])
  expect(missingFrom('Python was not found')).toBeUndefined()
})

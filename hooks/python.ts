import type { EngineInterface as Engine } from 'claude-code'

// Ce Python pornește helper-ul. `python` din PATH nu e de ajuns: poate lipsi (Python abia instalat, PATH-ul se vede
// abia după repornirea editorului), poate fi scurtătura goală din Microsoft Store sau altă versiune, fără pachete.
// „Actualizează conectorul” pune pachetele în Python 3.12, deci îl căutăm și pe acela, inclusiv la calea lui de pe disc.

// Fără primele două fx_sign.py nici nu pornește; fără celelalte lipsesc doar unele unelte.
const ESSENTIAL = ['fitz', 'PIL']
const MODULES = [...ESSENTIAL, 'numpy', 'requests', 'pyhanko', 'pdf2docx', 'openpyxl']
// find_spec, nu import: 0,1 s în loc de 1 s.
const PROBE = `import importlib.util as u; print('FX:' + ','.join(m for m in '${MODULES.join(' ')}'.split() if not u.find_spec(m)))`

// Pachetele care lipsesc, din ce a scris proba; undefined = comanda nu e un Python care merge.
export function missingFrom(stdout: string): string[] | undefined {
  const m = /^FX:(.*)$/m.exec(stdout.replace(/\r/g, ''))
  return m ? m[1]!.split(',').filter(Boolean) : undefined
}

async function probe($: Engine, argv: string[]): Promise<string[] | undefined> {
  try {
    const r = await $.process.run([...argv, '-c', PROBE], { timeoutMs: 15000 })
    return r.exitCode === 0 ? missingFrom(r.stdout) : undefined
  } catch {
    return undefined // nu există
  }
}

async function find($: Engine): Promise<string[]> {
  const local = await $.env.get('LOCALAPPDATA')
  const candidates = [['python'], ['py', '-3.12'], ...(local ? [[`${local}\\Programs\\Python\\Python312\\python.exe`]] : [])]
  let best: { argv: string[]; missing: string[] } | undefined
  for (const argv of candidates) {
    const missing = await probe($, argv)
    if (!missing) continue
    if (!missing.length) return argv
    if (!best || missing.length < best.missing.length) best = { argv, missing }
  }
  if (best && !best.missing.some(m => ESSENTIAL.includes(m))) return best.argv
  const file = `${$.plugin.root}\\requirements.txt`
  throw new Error(
    best
      ? `Lipsesc pachetele Python ale PDF Sign. Spune-i lui Claude: „instalează în Python 3.12 pachetele din ${file}”.`
      : `PDF Sign are nevoie de Python 3.12. Spune-i lui Claude: „instalează Python 3.12, apoi pachetele din ${file}”.`,
  )
}

let found: Promise<string[]> | undefined
// O singură căutare pe sesiune. Eșecul nu se ține minte: după instalare merge la următorul clic, fără repornire.
export function python($: Engine): Promise<string[]> {
  found ??= find($).catch(err => {
    found = undefined
    throw err
  })
  return found
}

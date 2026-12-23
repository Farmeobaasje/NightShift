/* What kind of line is this? (19-12 owner: "de fouten die Fout weergeven die geen echte fout is, moeten we anders categoriseren")
   Fout         = something in NightShift itself went wrong and may need you (Docker, Codex, Git, disk, a crash).
   Bijgestuurd  = NightShift refused or undid a step of the model. The guard did its work, the files are fine, the model tries again.
   Rode controle = a test, build or command did not pass yet. Normal while building; the cycle result tells whether it is solved. */
export type Kind = 'fout' | 'bijgestuurd' | 'rood' | 'waarschuwing' | 'codex' | 'nie' | 'test' | 'browser' | 'sessie' | 'model' | 'overig';
export const KINDS: { id: Kind; label: string; one: string; about?: string }[] = [
  { id: 'fout', label: 'Fouten', one: 'Fout', about: 'Er ging iets mis in NightShift zelf. Kijk hier als eerste naar.' },
  { id: 'bijgestuurd', label: 'Bijgestuurd', one: 'Bijgestuurd', about: 'NightShift weigerde een stap van het model of draaide die terug. Je bestanden zijn in orde en het model probeert het opnieuw.' },
  { id: 'rood', label: 'Rode controles', one: 'Rode controle', about: 'Een test, build of commando slaagde nog niet. Dat is normaal tijdens het bouwen.' },
  { id: 'waarschuwing', label: 'Waarschuwingen', one: 'Waarschuwing' }, { id: 'sessie', label: 'Sessies', one: 'Sessie' },
  { id: 'test', label: 'Bouwen en tests', one: 'Bouw of test' }, { id: 'browser', label: 'Browser', one: 'Browser' }, { id: 'codex', label: 'Codex', one: 'Codex' },
  { id: 'nie', label: 'NIE', one: 'NIE' }, { id: 'model', label: 'Model', one: 'Model' }, { id: 'overig', label: 'Overig', one: 'Overig' },
];
const RULES: [Kind, RegExp][] = [
  ['nie', /^NIE[: ](?!.*\b(mislukt|failed|error|traceback|kapot)\b)/i],
  ['fout', /\b(error|exception|traceback|mislukt|failed|fatal|halt|kapot)\b|\bfout(en)?\b|✖|exit [1-9]\d*/i],
  ['waarschuwing', /waarschuw|geparkeerd|zit vast|vastgelopen|\blus(sen)?\b|teruggedraaid|zonder vooruitgang|time-?out|niet op tijd|aandacht|degraded|beperkt/i],
  ['nie', /^NIE[: ]/],
  ['codex', /codex|werkorder|gpt-/i],
  ['browser', /browser|controle L\d|screenshot|schermformat|playwright|chromium/i],
  ['test', /build|tests?\b|verificatie|\bqa\b|npm|afhankelijkhed|dependencies/i],
  ['sessie', /sessie|criteri|goedgekeurd|afgerond/i],
  ['model', /model|stap \d+|tokens|context|lora|ollama/i],
];
const HARMLESS = /\b(geen|0) (open )?fout|fouten 0|0 open fouten/i;
// 17-12: a step line ends with " — <the model's own reasoning>". Words there are the model's intent, not the outcome.
const outcome = (msg: string) => (/Cyclus \d+ · stap \d+:/.test(msg) && msg.includes(' — ') ? msg.slice(0, msg.indexOf(' — ')) : msg);

const STEP = /^Cyclus \d+ · stap \d+: .*? → FOUT: (.*)$/s;
// a step that failed because something around the model broke: that stays an error
const BROKE = /^(?:\w*(?:Error|Exception)\b(?!:? executing)|Traceback|Docker|Git:|Halt\b|Interne fout|Timeout\b|Verbinding|Geen verbinding)|no space left|schijf (?:is )?vol|niet bereikbaar|connection refused|reageert niet op tijd/i;
const GUIDED = /^Cyclus \d+(?: · stap \d+)?: (?:wijziging teruggedraaid door de Diff Guard|reviewer keurt de wijziging af|twee keer dezelfde fout op|twee aanpakken mislukt op|\d+ wijzigingen op .* zonder effect|ook het geïsoleerde herstel|\d+ acties alleen gelezen|lus-waarschuwing|geïsoleerd herstel van|snelle controle vindt een fout|het lokale model maakte het werk van Codex stuk|.* is verzwakt en staat weer op)|^Microtaak \S+: \d+ actions without/;
const RED = /^(?:Commando: .*|Cycle \d+ [^:]*): exit ([1-9]\d*) in /s;
const INFRA_EXIT = new Set(['125', '126', '127', '137']);   // Docker itself, or killed for lack of memory
const ROOT = /^Cyclus \d+: hoofdoorzaak TEST_COMPILE_FAILED|^Quality Gate: sessie blijft open/;
const STOPPED = /mislukt: Gestopt op verzoek/;
const BUILD_FILES = /^Codex-wijziging aan (?:\S*\/)?(?:build|\.cxx|\.gradle|dist|node_modules|target)\/\S* kon niet worden teruggedraaid/;
const BEFORE = /fout\(en\) die er vóór deze run al waren|^Alleen tests van een geparkeerde sessie falen/;
const STEP_OK = /^Cyclus \d+ · stap \d+: (?:[a-z_]+|run \$) /;   // a step that went well: words in a search text or command are no outcome
const TOLD = /^Diagnose voor het model/;

export function classify(raw: string): Kind {
  const msg = outcome(raw);
  const step = STEP.exec(raw);
  if (step) return BROKE.test(step[1].slice(0, 140)) ? 'fout' : 'bijgestuurd';
  if (GUIDED.test(msg)) return 'bijgestuurd';
  if (TOLD.test(msg)) return 'model';
  const red = RED.exec(msg);
  if (red) return msg.startsWith('Cycle ') && INFRA_EXIT.has(red[1]) ? 'fout' : 'rood';
  if (ROOT.test(msg)) return 'rood';
  if (STOPPED.test(msg)) return 'codex';
  if (BUILD_FILES.test(msg) || BEFORE.test(msg)) return 'waarschuwing';
  return (RULES.find(([k, re]) => re.test(msg) && !(k === 'fout' && raw.includes(' — ') && STEP_OK.test(raw)) && !(k === 'fout' && HARMLESS.test(msg) && !/\b(error|traceback|mislukt|failed)\b/i.test(msg)))?.[0]) ?? 'overig';
}
/** The text on screen. The log file, copying and saving keep the original words. */
export const display = (kind: Kind, msg: string) => (kind === 'bijgestuurd' ? msg.replace(' → FOUT: ', ' → niet uitgevoerd: ') : msg);

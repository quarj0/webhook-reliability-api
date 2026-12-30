// The extracted dashboard still contains legacy @ts-nocheck modules.
// Check missing runtime bindings even in these files without enforcing unrelated
// migration-era implicit-any/type-shape errors.
import path from 'node:path';
import ts from 'typescript';

const configPath = ts.findConfigFile(process.cwd(), ts.sys.fileExists, 'tsconfig.json');
if (!configPath) throw new Error('tsconfig.json not found');
const config = ts.readConfigFile(configPath, ts.sys.readFile);
if (config.error) throw new Error(ts.flattenDiagnosticMessageText(config.error.messageText, '\n'));
const parsed = ts.parseJsonConfigFileContent(config.config, ts.sys, path.dirname(configPath));
const dashboardDir = path.resolve('src/components/new-dashboard');
const isDashboard = file => path.resolve(file).startsWith(dashboardDir + path.sep);
const restoredEntry = path.resolve('src/components/dashboard-preintegration/dashboard.jsx');
const options = { ...parsed.options, allowJs: true, checkJs: true, incremental: false };
const host = ts.createCompilerHost(options);
const original = host.getSourceFile.bind(host);
host.getSourceFile = (fileName, languageVersion, onError, shouldCreateNewSourceFile) => {
  const source = original(fileName, languageVersion, onError, shouldCreateNewSourceFile);
  if (!source || !isDashboard(fileName) || !source.text.includes('@ts-nocheck')) return source;
  return ts.createSourceFile(fileName, source.text.replaceAll('@ts-nocheck', 'ts-check-bind'), languageVersion, true);
};
const program = ts.createProgram([...parsed.fileNames, restoredEntry], options, host);
// Unresolved lexical identifiers, missing shorthand values, and missing imports
// are runtime failures even when a transpiler successfully emits JavaScript.
const codes = new Set([2304, 2552, 18004, 2305, 2459, 2448, 2454]);
const failures = program.getSourceFiles()
  .filter(source => isDashboard(source.fileName) || path.resolve(source.fileName) === restoredEntry)
  .flatMap(source => program.getSemanticDiagnostics(source))
  .filter(diagnostic => diagnostic.file && path.resolve(diagnostic.file.fileName) === restoredEntry
    ? [2448, 2454].includes(diagnostic.code) : codes.has(diagnostic.code));
if (failures.length) {
  console.error(ts.formatDiagnosticsWithColorAndContext(failures, {
    getCanonicalFileName: file => file,
    getCurrentDirectory: ts.sys.getCurrentDirectory,
    getNewLine: () => ts.sys.newLine,
  }));
  process.exitCode = 1;
}

// Bounded declarative routing; no JavaScript evaluation or arbitrary expressions.
export type Condition = { path: string; operator: 'exists' | 'equals' | 'not_equals'; value?: unknown };
export type Mapping = Record<string, string>;
const forbidden = new Set(['__proto__', 'constructor', 'prototype']);
export function validPath(path: string) {
  return path.length <= 160 && path.split('.').length <= 16 && path.split('.').every(part => /^[A-Za-z0-9_$-]+$/.test(part) && !forbidden.has(part));
}
export function readPath(payload: unknown, path: string): unknown {
  if (!validPath(path)) return undefined;
  let current = payload;
  for (const part of path.split('.')) {
    if (current === null || typeof current !== 'object' || !Object.prototype.hasOwnProperty.call(current, part)) return undefined;
    current = (current as Record<string,unknown>)[part];
  }
  return current;
}
const scalar = (x: unknown) => x === null || typeof x === 'string' || typeof x === 'boolean' || (typeof x === 'number' && Number.isFinite(x));
export function parseConditions(text: string): Condition[] {
  if (text.length > 12000) throw Error('Conditions exceed the allowed size.');
  const values: unknown = JSON.parse(text || '[]');
  if (!Array.isArray(values) || values.length > 20) throw Error('Use a JSON array of at most 20 conditions.');
  return values.map(item => {
    if (!item || typeof item !== 'object' || typeof item.path !== 'string' || !validPath(item.path) || !['exists','equals','not_equals'].includes(item.operator) || (item.operator !== 'exists' && !scalar(item.value))) throw Error('Each condition needs a valid dot path, operator and (except exists) scalar value.');
    return {path:item.path,operator:item.operator,...(item.operator==='exists'?{}:{value:item.value})};
  });
}
export function parseMapping(text: string): Mapping {
  if (text.length > 12000) throw Error('Mapping exceeds the allowed size.');
  const value: unknown=JSON.parse(text || '{}');
  if (!value || Array.isArray(value) || typeof value!=='object' || Object.keys(value).length>30) throw Error('Use a JSON object with at most 30 output fields.');
  for (const [key,path] of Object.entries(value)) {
    if (!/^[A-Za-z0-9_$-]{1,80}$/.test(key) || forbidden.has(key) || typeof path!=='string' || !validPath(path)) throw Error('Map safe output field names to valid payload dot paths.');
  }
  return value as Mapping;
}
export function matchesConditions(conditions: Condition[], payload: unknown) {
  return conditions.every(condition => {
    const actual=readPath(payload,condition.path);
    return condition.operator==='exists' ? actual!==undefined : actual!==undefined && (condition.operator==='equals' ? actual===condition.value : actual!==condition.value);
  });
}
export function transformPayload(payload: unknown, mapping: Mapping, mode: string, eventType: string) {
  const projected = Object.keys(mapping).length ? Object.fromEntries(Object.entries(mapping).map(([key,path])=>[key,readPath(payload,path)??null])) : payload;
  return mode==='envelope' ? {event:eventType,data:projected} : projected;
}

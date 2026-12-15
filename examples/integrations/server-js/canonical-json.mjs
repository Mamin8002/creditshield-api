import { createHash } from "node:crypto";

export const MAX_NUMBER_LEXEME_LENGTH = 128;
export const MAX_NUMBER_EXPONENT = 1000;
export const MAX_CANONICAL_NUMBER_LENGTH = 2048;

export class CanonicalJSONError extends TypeError {}

const NUMBER = /-?(?:0|[1-9][0-9]*)(?:\.[0-9]+)?(?:[eE][+-]?[0-9]+)?/y;

class DecimalLexeme {
  constructor(source) {
    if (source.length > MAX_NUMBER_LEXEME_LENGTH) {
      throw new CanonicalJSONError("JSON number lexeme exceeds the supported length");
    }
    const exponentPart = /[eE]([+-]?[0-9]+)$/.exec(source);
    const explicitExponent = exponentPart ? BigInt(exponentPart[1]) : 0n;
    const fractionLength = (source.split(/[eE]/, 1)[0].split(".")[1] ?? "").length;
    const scaleExponent = explicitExponent - BigInt(fractionLength);
    if (scaleExponent < -BigInt(MAX_NUMBER_EXPONENT) || scaleExponent > BigInt(MAX_NUMBER_EXPONENT)) {
      throw new CanonicalJSONError("JSON number exponent is outside the supported range");
    }
    this.source = source;
    this.exponent = explicitExponent;
    Object.freeze(this);
  }
}

function validateUnicode(value) {
  for (let i = 0; i < value.length; i += 1) {
    const unit = value.charCodeAt(i);
    if (unit >= 0xd800 && unit <= 0xdbff) {
      const next = value.charCodeAt(i + 1);
      if (!(next >= 0xdc00 && next <= 0xdfff)) {
        throw new CanonicalJSONError("unpaired Unicode surrogate is forbidden");
      }
      i += 1;
    } else if (unit >= 0xdc00 && unit <= 0xdfff) {
      throw new CanonicalJSONError("unpaired Unicode surrogate is forbidden");
    }
  }
}

function decodeString(source, state) {
  if (source[state.index] !== '"') throw new CanonicalJSONError("expected JSON string");
  state.index += 1;
  let result = "";
  while (state.index < source.length) {
    const char = source[state.index++];
    if (char === '"') {
      validateUnicode(result);
      return result;
    }
    if (char.charCodeAt(0) < 0x20) throw new CanonicalJSONError("unescaped control character in JSON string");
    if (char !== "\\") {
      result += char;
      continue;
    }
    if (state.index >= source.length) throw new CanonicalJSONError("unterminated JSON escape");
    const escaped = source[state.index++];
    const simple = { '"': '"', "\\": "\\", "/": "/", b: "\b", f: "\f", n: "\n", r: "\r", t: "\t" };
    if (Object.hasOwn(simple, escaped)) {
      result += simple[escaped];
    } else if (escaped === "u") {
      const hex = source.slice(state.index, state.index + 4);
      if (!/^[0-9a-fA-F]{4}$/.test(hex)) throw new CanonicalJSONError("invalid Unicode escape");
      result += String.fromCharCode(Number.parseInt(hex, 16));
      state.index += 4;
    } else {
      throw new CanonicalJSONError("invalid JSON escape");
    }
  }
  throw new CanonicalJSONError("unterminated JSON string");
}

function parseValue(source, state) {
  skipWhitespace(source, state);
  const char = source[state.index];
  if (char === '"') return decodeString(source, state);
  if (char === "{") {
    state.index += 1;
    skipWhitespace(source, state);
    const result = Object.create(null);
    if (source[state.index] === "}") { state.index += 1; return result; }
    while (true) {
      skipWhitespace(source, state);
      const key = decodeString(source, state);
      if (Object.hasOwn(result, key)) throw new CanonicalJSONError(`duplicate JSON object key: ${key}`);
      skipWhitespace(source, state);
      if (source[state.index++] !== ":") throw new CanonicalJSONError("expected colon after object key");
      result[key] = parseValue(source, state);
      skipWhitespace(source, state);
      const delimiter = source[state.index++];
      if (delimiter === "}") return result;
      if (delimiter !== ",") throw new CanonicalJSONError("expected comma or object end");
    }
  }
  if (char === "[") {
    state.index += 1;
    skipWhitespace(source, state);
    const result = [];
    if (source[state.index] === "]") { state.index += 1; return result; }
    while (true) {
      result.push(parseValue(source, state));
      skipWhitespace(source, state);
      const delimiter = source[state.index++];
      if (delimiter === "]") return result;
      if (delimiter !== ",") throw new CanonicalJSONError("expected comma or array end");
    }
  }
  if (char === "t" && source.startsWith("true", state.index)) { state.index += 4; return true; }
  if (char === "f" && source.startsWith("false", state.index)) { state.index += 5; return false; }
  if (char === "n" && source.startsWith("null", state.index)) { state.index += 4; return null; }
  NUMBER.lastIndex = state.index;
  const match = NUMBER.exec(source);
  if (match) {
    state.index = NUMBER.lastIndex;
    return new DecimalLexeme(match[0]);
  }
  throw new CanonicalJSONError("invalid JSON value");
}

function skipWhitespace(source, state) {
  while (source[state.index] === " " || source[state.index] === "\t" || source[state.index] === "\r" || source[state.index] === "\n") {
    state.index += 1;
  }
}

export function parseJsonPreservingNumbers(raw) {
  let source;
  if (typeof raw === "string") source = raw;
  else if (raw instanceof Uint8Array) {
    try { source = new TextDecoder("utf-8", { fatal: true, ignoreBOM: true }).decode(raw); }
    catch { throw new CanonicalJSONError("request body must be valid UTF-8"); }
  } else throw new CanonicalJSONError("JSON input must be a string or UTF-8 bytes");
  if (source.startsWith("\ufeff")) throw new CanonicalJSONError("UTF-8 BOM is forbidden");
  try {
    const state = { index: 0 };
    const value = parseValue(source, state);
    skipWhitespace(source, state);
    if (state.index !== source.length) throw new CanonicalJSONError("trailing JSON content");
    return value;
  } catch (error) {
    if (error instanceof CanonicalJSONError) throw error;
    throw new CanonicalJSONError("invalid JSON document");
  }
}

function compareCodePoints(left, right) {
  const a = Array.from(left, (char) => char.codePointAt(0));
  const b = Array.from(right, (char) => char.codePointAt(0));
  for (let i = 0; i < Math.min(a.length, b.length); i += 1) {
    if (a[i] !== b[i]) return a[i] - b[i];
  }
  return a.length - b.length;
}

function quote(value) {
  validateUnicode(value);
  let output = '"';
  for (const char of value) {
    const code = char.codePointAt(0);
    if (char === '"') output += '\\"';
    else if (char === "\\") output += "\\\\";
    else if (code <= 0x1f) output += `\\u${code.toString(16).padStart(4, "0")}`;
    else output += char;
  }
  return `${output}"`;
}

function canonicalNumber(value) {
  const source = value.source;
  if (/^-?0(?:\.0+)?(?:[eE][+-]?\d+)?$/.test(source)) return "0";
  const negative = source.startsWith("-");
  const unsigned = negative ? source.slice(1) : source;
  const [mantissa] = unsigned.split(/[eE]/);
  const exponent = value.exponent;
  const [whole, fraction = ""] = mantissa.split(".");
  let digits = whole + fraction;
  digits = digits.replace(/^0+/, "");
  const leading = (whole + fraction).length - (whole + fraction).replace(/^0+/, "").length;
  const point = BigInt(whole.length) + exponent - BigInt(leading);
  digits = digits.replace(/0+$/, "");
  if (digits.length === 0) return "0";
  let rendered;
  if (point <= 0n) rendered = `0.${"0".repeat(Number(-point))}${digits}`;
  else if (point >= BigInt(digits.length)) rendered = `${digits}${"0".repeat(Number(point - BigInt(digits.length)))}`;
  else rendered = `${digits.slice(0, Number(point))}.${digits.slice(Number(point))}`;
  if (rendered.length > MAX_CANONICAL_NUMBER_LENGTH) throw new CanonicalJSONError("expanded JSON number exceeds the supported length");
  return `${negative ? "-" : ""}${rendered}`;
}

export function canonicalJsonText(value) {
  if (value === null) return "null";
  if (value === true) return "true";
  if (value === false) return "false";
  if (typeof value === "string") return quote(value);
  if (value instanceof DecimalLexeme) return canonicalNumber(value);
  if (Array.isArray(value)) return `[${value.map(canonicalJsonText).join(",")}]`;
  if (value && typeof value === "object") {
    const keys = Object.keys(value).sort(compareCodePoints);
    return `{${keys.map((key) => `${quote(key)}:${canonicalJsonText(value[key])}`).join(",")}}`;
  }
  throw new CanonicalJSONError("unsupported JSON value type");
}

export function canonicalJsonBytes(value) {
  return Buffer.from(canonicalJsonText(value), "utf8");
}

export function canonicalSha256(value) {
  return createHash("sha256").update(canonicalJsonBytes(value)).digest("hex");
}

export function canonicalizeJson(raw) {
  return canonicalJsonText(parseJsonPreservingNumbers(raw));
}

export function canonicalizeJsonBytes(raw) {
  return Buffer.from(canonicalizeJson(raw), "utf8");
}

export function decisionDataHash({ schemaVersion, operation, body }) {
  if (!schemaVersion || !["REGISTER_DECISION", "REVISE_DECISION"].includes(operation)) {
    throw new CanonicalJSONError("invalid decision hash schema or operation");
  }
  return canonicalSha256(["bind-v1", schemaVersion, operation, body]);
}

export function operationFingerprint({ operationId, target, body, contextRef, subject, profileVersion, expectedDialogVersion, semanticParams }) {
  if (!operationId) throw new CanonicalJSONError("operationId is required for an operation fingerprint");
  const asIntegerLexeme = (value) => {
    if (value === null || value === undefined) return null;
    if (!Number.isSafeInteger(value)) throw new CanonicalJSONError("fingerprint integer metadata must be a safe integer");
    return new DecimalLexeme(String(value));
  };
  const normalizedContext = contextRef === null || contextRef === undefined
    ? null : [contextRef[0], asIntegerLexeme(contextRef[1])];
  return canonicalSha256(["op-v1", "creditshield.rest.v1", operationId, target ?? null, body,
    normalizedContext, subject ?? null, profileVersion ?? null, asIntegerLexeme(expectedDialogVersion), semanticParams ?? null]);
}

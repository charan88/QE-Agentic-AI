/**
 * Minimal recursive XML-to-JSON parser for ParaBank's limited XML shapes.
 * Handles: <root><child>value</child></root> and repeated siblings (<items><item>...</item><item>...</item></items>).
 * Strips namespaces, ignores XML declarations and processing instructions.
 */

type XmlNode = XmlObject | string | null;
type XmlObject = { [key: string]: XmlNode };

function isObject(v: XmlNode): v is XmlObject {
  return v !== null && typeof v === 'object' && !Array.isArray(v);
}

function decode(s: string): string {
  return s
    .replace(/&lt;/g, '<')
    .replace(/&gt;/g, '>')
    .replace(/&amp;/g, '&')
    .replace(/&apos;/g, "'")
    .replace(/&quot;/g, '"');
}

export function parseXml(xml: string): XmlObject {
  // Remove XML declaration
  let s = xml.replace(/<\?xml[^?]*\?>/gi, '').trim();
  // Remove namespaces: <ns:tag> → <tag>
  s = s.replace(/<\/?[\w-]+:([\w-]+)/g, '<$1');
  s = s.replace(/<([\w-]+)[^>]*\s+[\w-]+:[\w-]+\s*=\s*["'][^"']*["']/g, '<$1');
  // Recursive descent parser
  function parse(src: string): XmlNode {
    if (!src) return null;
    const tagMatch = src.match(/^<([^\s>]+)([^>]*)>([\s\S]*)<\/\1>$/);
    if (!tagMatch) {
      // No child tags, just text content
      const text = decode(src.trim());
      return text || null;
    }
    const [, tagName, attrs, inner] = tagMatch;
    const obj: XmlObject = {};

    // Parse attributes
    if (attrs.trim()) {
      const attrRe = /(\w+)\s*=\s*["']([^"']*)["']/g;
      let m: RegExpExecArray | null;
      while ((m = attrRe.exec(attrs)) !== null) {
        obj[`@${m[1]}`] = m[2];
      }
    }

    if (!inner.trim()) {
      obj._ = '';
      return obj;
    }

    // Check for child tags
    const childTagRe = /<(\w+)[^>]*>[\s\S]*?<\/\1>/g;
    if (!childTagRe.test(inner)) {
      // Text only
      obj._ = decode(inner.trim());
      return obj;
    }

    // Reset lastIndex
    childTagRe.lastIndex = 0;

    // Collect all child tags
    const children: Array<{ name: string; value: XmlNode }> = [];
    let match: RegExpExecArray | null;
    while ((match = childTagRe.exec(inner)) !== null) {
      const openTag = match[0];
      const tagN = match[1];
      children.push({ name: tagN, value: parse(openTag) });
    }

    // Remaining text
    const remaining = inner.replace(childTagRe, '').trim();

    for (const { name, value } of children) {
      if (isObject(obj[name])) {
        // Already seen → make array
        if (Array.isArray(obj[name])) {
          (obj[name] as XmlNode[]).push(value);
        } else {
          obj[name] = [obj[name], value];
        }
      } else {
        obj[name] = value;
      }
    }

    if (remaining) {
      obj._ = decode(remaining);
    }

    return obj;
  }

  // Try to parse the whole string
  const rootMatch = s.match(/^<(\w+)([^>]*)>([\s\S]*)<\/\1>$/);
  if (!rootMatch) {
    return {};
  }
  const [, rootTag, , rootInner] = rootMatch;
  const result = parse(s);
  if (isObject(result) && result[rootTag] === undefined) {
    return { [rootTag]: result };
  }
  return result;
}

/** Extract the text value from a parsed XmlObject node (handles _ and text children). */
export function textOf(node: XmlNode): string {
  if (node === null || node === undefined) return '';
  if (typeof node === 'string') return node;
  if (Array.isArray(node)) return textOf(node[0]);
  if (isObject(node)) {
    if (typeof node._ === 'string') return node._;
    // Return first child text
    const keys = Object.keys(node).filter(k => !k.startsWith('@'));
    if (keys.length === 0) return '';
    return textOf(node[keys[0]]);
  }
  return String(node);
}

/** Extract integer from parsed node. */
export function intOf(node: XmlNode): number {
  const t = textOf(node).trim();
  return parseInt(t, 10) || 0;
}

/** Extract float from parsed node. */
export function floatOf(node: XmlNode): number {
  const t = textOf(node).trim().replace(/,/g, '');
  return parseFloat(t) || 0;
}

/** Collect all child objects with a given tag name into an array. */
export function collect<T extends XmlObject>(obj: XmlObject, tag: string): T[] {
  const val = obj[tag];
  if (!val) return [];
  if (Array.isArray(val)) return val as T[];
  return [val as T];
}

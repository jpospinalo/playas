import { decodeString } from "micromark-util-decode-string";
import remarkGfm from "remark-gfm";
import remarkParse from "remark-parse";
import { unified } from "unified";
import type { QueryRoute } from "@/lib/types";

const parser = unified().use(remarkParse).use(remarkGfm).freeze();
type MarkdownTree = ReturnType<typeof parser.parse>;
type MarkdownNode = MarkdownTree["children"][number];

const CITATION_MARKER = /\[doc(\d+)\]/gi;

function isEscaped(text: string, index: number): boolean {
	let start = index;
	while (start > 0 && text[start - 1] === "\\") start -= 1;
	return (index - start) % 2 !== 0;
}

interface LiteralMarker {
	number: number;
	text: string;
	offset: number;
}

// El parser retira, al inicio de cada línea de continuación, la sangría y los
// marcadores `>` de las citas en bloque, y al final de cada línea, los espacios.
function isLinePrefixChar(char: string | undefined): boolean {
	return char === " " || char === "\t" || char === ">";
}

function isLineSuffixChar(char: string | undefined): boolean {
	return char === " " || char === "\t";
}

function leadingRun(text: string, isRunChar: (char: string | undefined) => boolean): number {
	let length = 0;
	while (length < text.length && isRunChar(text[length])) length += 1;
	return length;
}

function trailingRun(text: string, isRunChar: (char: string | undefined) => boolean): number {
	let length = 0;
	while (length < text.length && isRunChar(text[text.length - 1 - length])) length += 1;
	return length;
}

/**
 * Ubica una línea visible dentro de su línea fuente en tiempo lineal.
 *
 * Los caracteres de prefijo y sufijo se decodifican a sí mismos, así que la
 * línea visible solo puede ser `P + decode(núcleo) + S`, donde P es un final
 * del prefijo fuente y S un inicio del sufijo fuente. El núcleo contiene un
 * carácter que no es de prefijo, lo que fija de forma única la longitud de P
 * y la de S. Si esa única combinación no reconstruye la línea visible, la
 * alineación es ambigua y se devuelve null.
 */
function alignLine(source: string, visible: string): string | null {
	const coreStart = leadingRun(source, isLinePrefixChar);
	const coreEnd = Math.max(coreStart, source.length - trailingRun(source, isLineSuffixChar));
	const core = decodeString(source.slice(coreStart, coreEnd));
	const coreLead = leadingRun(core, isLinePrefixChar);
	if (coreLead === core.length) return null;

	const keptPrefix = leadingRun(visible, isLinePrefixChar) - coreLead;
	const keptSuffix = trailingRun(visible, isLineSuffixChar) - trailingRun(core, isLineSuffixChar);
	if (keptPrefix < 0 || keptPrefix > coreStart) return null;
	if (keptSuffix < 0 || keptSuffix > source.length - coreEnd) return null;
	if (keptPrefix + core.length + keptSuffix !== visible.length) return null;

	const segment = source.slice(coreStart - keptPrefix, coreEnd + keptSuffix);
	return decodeString(segment) === visible ? segment : null;
}

/**
 * Marcas escritas literalmente en el Markdown, con su posición en el texto
 * visible del nodo. Las marcas producidas por entidades o escapes no son
 * literales y quedan como texto. Una línea sin alineación única tampoco
 * aporta marcas.
 */
function literalMarkers(original: string, visible: string): LiteralMarker[] {
	// Sin normalización de espacios, el nodo completo se decodifica como un
	// solo tramo. Si no, se alinea línea por línea.
	const whole = original === visible || decodeString(original) === visible;
	const sourceLines = whole ? [original] : original.split("\n");
	const visibleLines = whole ? [visible] : visible.split("\n");
	// Una entidad que produce un salto de línea impide emparejar las líneas:
	// la alineación es ambigua y todas las marcas del nodo quedan como texto.
	if (sourceLines.length !== visibleLines.length) return [];

	const markers: LiteralMarker[] = [];
	let lineOffset = 0;
	for (const [index, visibleLine] of visibleLines.entries()) {
		const segment = whole ? sourceLines[index] : alignLine(sourceLines[index], visibleLine);
		if (segment !== null) {
			// Decodifica por tramos entre marcas para no repetir el prefijo.
			let consumed = 0;
			let decodedLength = 0;
			for (const marker of segment.matchAll(CITATION_MARKER)) {
				const number = Number(marker[1]);
				if (isEscaped(segment, marker.index) || !Number.isSafeInteger(number)) continue;
				decodedLength += decodeString(segment.slice(consumed, marker.index)).length;
				consumed = marker.index + marker[0].length;
				const offset = decodedLength;
				decodedLength += marker[0].length;
				if (!visibleLine.startsWith(marker[0], offset)) continue;
				markers.push({ number, text: marker[0], offset: lineOffset + offset });
			}
		}
		lineOffset += visibleLine.length + 1;
	}
	return markers;
}

function markCitations(tree: MarkdownTree, markdown: string): ReadonlySet<number> {
	const indices = new Set<number>();

	function visit(children: MarkdownNode[]) {
		for (let i = children.length - 1; i >= 0; i -= 1) {
			const node = children[i];
			// Un enlace escrito por el modelo no puede originar un badge.
			if (node.type === "link" || node.type === "linkReference") continue;
			if ("children" in node) visit(node.children);
			if (node.type !== "text") continue;

			const start = node.position?.start.offset;
			const end = node.position?.end.offset;
			if (start === undefined || end === undefined) continue;
			const original = markdown.slice(start, end);
			if (original.search(CITATION_MARKER) < 0) continue;

			const markers = literalMarkers(original, node.value);
			if (markers.length === 0) continue;

			const replacement: MarkdownNode[] = [];
			let cursor = 0;
			for (const { number, text, offset } of markers) {
				if (cursor < offset) {
					replacement.push({ type: "text", value: node.value.slice(cursor, offset) });
				}
				replacement.push({
					type: "link",
					url: "#docref",
					data: { hProperties: { "data-atlas-citation": number } },
					children: [{ type: "text", value: text }],
				});
				indices.add(number);
				cursor = offset + text.length;
			}
			if (cursor < node.value.length) {
				replacement.push({ type: "text", value: node.value.slice(cursor) });
			}
			children.splice(i, 1, ...replacement);
		}
	}

	visit(tree.children);
	return indices;
}

export function citedIndices(markdown: string): ReadonlySet<number> {
	return markdown.search(CITATION_MARKER) < 0
		? new Set()
		: markCitations(parser.parse(markdown), markdown);
}

export function remarkCitationMarkers() {
	return (tree: MarkdownTree, file: { toString(): string }) => {
		markCitations(tree, file.toString());
	};
}

/**
 * Prepares the raw LLM text for ReactMarkdown:
 * 1. Normalizes line endings.
 * 2. Ensures blank lines before list markers so remark parses them as <ul>/<ol>.
 * 3. Ensures blank lines after standalone **Title** lines (lines whose entire
 *    content is bold text) so the title and the following paragraph are separate
 *    <p> elements instead of being merged into one.
 */
export function prepareMarkdown(raw: string): string {
	let text = raw.replace(/\r\n/g, "\n").replace(/\r/g, "\n");
	// Blank line before list markers immediately following non-blank content.
	text = text.replace(/([^\n])\n([ \t]*[-*+] |[ \t]*\d+\. )/g, "$1\n\n$2");
	// Blank line after a line whose entire content is **bold** (section titles).
	// Pattern: line is exactly **...** (optionally with trailing spaces/asterisks
	// as in **Title** *(optional note)*), followed immediately by a non-blank line.
	text = text.replace(/^(\*\*[^*\n]+\*\*[^\n]*)\n([^\n])/gm, "$1\n\n$2");
	return text;
}

export function supportsCitationWarnings(route?: QueryRoute): boolean {
	return route === undefined || route === "in_scope";
}

export function missingCitationWarning(
	indices: ReadonlySet<number>,
	hasFragment: (index: number) => boolean,
): string {
	const count = [...indices].filter((index) => !hasFragment(index)).length;
	if (count === 0) return "";
	return count === 1 ? "1 cita sin fuente disponible." : `${count} citas sin fuente disponible.`;
}

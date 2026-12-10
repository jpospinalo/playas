import { decodeString } from "micromark-util-decode-string";
import remarkGfm from "remark-gfm";
import remarkParse from "remark-parse";
import { unified } from "unified";

const parser = unified().use(remarkParse).use(remarkGfm).freeze();
type MarkdownTree = ReturnType<typeof parser.parse>;
type MarkdownNode = MarkdownTree["children"][number];

const CITATION_MARKER = /\[doc(\d+)\]/gi;

function isEscaped(text: string, index: number): boolean {
	let start = index;
	while (start > 0 && text[start - 1] === "\\") start -= 1;
	return (index - start) % 2 !== 0;
}

// Prefijo que el parser retira al inicio de cada línea de continuación:
// sangría y marcadores `>` de citas en bloque.
const LINE_PREFIX = /^[ \t>]*/;
// Espacios que el parser retira al final de cada línea.
const LINE_SUFFIX = /[ \t]*$/;

interface LiteralMarker {
	number: number;
	text: string;
	offset: number;
}

/**
 * Ubica cada línea visible dentro de su línea fuente. Devuelve el tramo
 * fuente solo si una única combinación de prefijo y sufijo retirados
 * reconstruye la línea visible; si no, la alineación es ambigua.
 */
function alignLine(source: string, visible: string): string | null {
	const maxStart = LINE_PREFIX.exec(source)?.[0].length ?? 0;
	const minEnd = source.length - (LINE_SUFFIX.exec(source)?.[0].length ?? 0);
	let match: string | null = null;
	for (let a = 0; a <= maxStart; a += 1) {
		for (let b = Math.max(a, minEnd); b <= source.length; b += 1) {
			const segment = source.slice(a, b);
			if (decodeString(segment) !== visible) continue;
			if (match !== null) return null;
			match = segment;
		}
	}
	return match;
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
			for (const marker of segment.matchAll(CITATION_MARKER)) {
				const number = Number(marker[1]);
				if (isEscaped(segment, marker.index) || !Number.isSafeInteger(number)) continue;
				const offset = decodeString(segment.slice(0, marker.index)).length;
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

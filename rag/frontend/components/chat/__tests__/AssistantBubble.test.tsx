import { render, screen } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { describe, expect, it, vi } from "vitest";
import { AssistantBubble } from "@/components/chat/AssistantBubble";
import { citedIndices } from "@/lib/citations";
import type { SourceGroup } from "@/lib/types";

const sources: SourceGroup[] = [
	{
		source: "sentencia-c-123.pdf",
		title: "Sentencia C-123 de 2020",
		doc_type: "jurisprudencia",
		metadata: {
			doc_type: "jurisprudencia",
			Corporación: "Corte Constitucional",
			Radicado: "C-123/20",
		},
		fragments: [
			{
				index: 1,
				content: "Contenido del fragmento citado.",
				metadata: {},
			},
		],
	},
];

function setup(text = "Una afirmación [doc1] y otra sin fuente [doc2].") {
	const onRate = vi.fn().mockResolvedValue(undefined);
	const utils = render(
		<AssistantBubble
			text={text}
			sources={sources}
			messageId="msg-1"
			isRated={false}
			onRate={onRate}
		/>,
	);
	return { ...utils, onRate };
}

describe("AssistantBubble — badges de cita", () => {
	it("habilita solo la cita al recibir su fragmento y permite abrirla con teclado", async () => {
		const user = userEvent.setup();
		const props = {
			text: "[Sitio](https://example.test/) [Doc1] [Nota](#docref-1)",
			messageId: "msg-1",
			isRated: false,
			onRate: vi.fn().mockResolvedValue(undefined),
		};
		const { container, rerender } = render(<AssistantBubble {...props} sources={[]} />);

		expect(screen.getByRole("button", { name: "Fuente 1 no disponible" })).toBeDisabled();
		expect(screen.queryByRole("link")).not.toBeInTheDocument();
		expect(screen.getByText("Nota").closest("a")).toBeNull();

		rerender(<AssistantBubble {...props} sources={sources} />);
		await user.tab();
		const badge = screen.getByRole("button", { name: "Ver fuente 1" });
		expect(badge).toHaveFocus();
		await user.keyboard("{Enter}");
		expect(container.querySelector(".doc-popover-content--scroll")).toHaveTextContent(
			"Contenido del fragmento citado.",
		);
		await user.keyboard("{Escape}");
		expect(badge).toHaveAttribute("aria-expanded", "false");
		expect(badge).toHaveFocus();
	});

	it("un badge con fragmento disponible no está deshabilitado y expone aria-expanded", async () => {
		const user = userEvent.setup();
		const { container } = setup();

		const badge = screen.getByRole("button", { name: "Ver fuente 1" });
		expect(badge).not.toBeDisabled();
		expect(badge).toHaveAttribute("aria-expanded", "false");

		await user.click(badge);

		// `aria-expanded` se recalcula de forma declarativa en cada
		// invocación de `a()` (ver comentario en AssistantBubble.tsx), sin
		// que eso añada `popover` a las dependencias del memo que produce
		// `a`: el badge NUNCA se desmonta/remonta al abrir/cerrar el popover;
		// por eso sigue siendo seguro reusar la misma referencia `badge`
		// capturada antes del click.
		expect(badge).toHaveAttribute("aria-expanded", "true");
		// El texto del fragmento también aparece en el acordeón de fuentes
		// (fuera del popover), así que se acota la búsqueda al popover.
		expect(
			container.querySelector(".doc-popover--rich"),
		).toHaveTextContent("Contenido del fragmento citado.");
	});

	it("un badge sin fragmento disponible usa disabled real, no solo aria-disabled", () => {
		setup();

		const missingBadge = screen.getByRole("button", {
			name: "Fuente 2 no disponible",
		});
		// Con `disabled` real (no solo `aria-disabled` + `pointer-events:none`
		// en CSS), queda fuera del orden de tabulación.
		expect(missingBadge).toBeDisabled();
		expect(missingBadge).toHaveAttribute("aria-disabled", "true");
	});

	it("abrir y cerrar el popover no desmonta el badge (preserva su identidad de nodo)", async () => {
		const user = userEvent.setup();
		setup();

		const badge = screen.getByRole("button", { name: "Ver fuente 1" });
		await user.click(badge); // abre
		await user.click(badge); // cierra (toggle)

		// Si `aria-expanded` volviera a ser una prop reactiva del render de
		// ReactMarkdown, React remontaría el botón en cada click (cambia la
		// identidad de la función que produce el elemento) y esta misma
		// referencia dejaría de estar en el documento.
		expect(badge).toBe(screen.getByRole("button", { name: "Ver fuente 1" }));
		expect(badge).toBeInTheDocument();
		expect(badge).toHaveAttribute("aria-expanded", "false");
	});

	it("el popover abierto ya no usa role=\"tooltip\" y es alcanzable por teclado", async () => {
		const user = userEvent.setup();
		const { container } = setup();

		await user.click(screen.getByRole("button", { name: "Ver fuente 1" }));

		expect(screen.queryByRole("tooltip")).not.toBeInTheDocument();
		// El texto del fragmento también aparece en el acordeón de fuentes
		// (fuera del popover), así que se busca acotado a la región
		// desplazable del popover en vez de por texto ambiguo.
		const scrollRegion = container.querySelector(
			".doc-popover-content--scroll",
		);
		expect(scrollRegion).toHaveAttribute("tabindex", "0");
		expect(scrollRegion).toHaveTextContent("Contenido del fragmento citado.");
	});

	it("el popover expone role=\"region\" (no es un contenedor sin rol)", async () => {
		const user = userEvent.setup();
		const { container } = setup();

		await user.click(screen.getByRole("button", { name: "Ver fuente 1" }));

		const popoverEl = container.querySelector(".doc-popover--rich");
		expect(popoverEl).toHaveAttribute("role", "region");
	});

	it("el recorte vertical respeta también el margen SUPERIOR frente al viewport", async () => {
		const user = userEvent.setup();
		const { container } = setup();

		await user.click(screen.getByRole("button", { name: "Ver fuente 1" }));

		// jsdom no calcula layout real: tanto el botón como el propio popover
		// devuelven un `getBoundingClientRect()` en (0,0,0,0). Con la posición
		// inicial (`btnRect.bottom - wrapperRect.top + POPOVER_GAP` = 0 - 0 + 6
		// = 6px) el popover queda por encima del margen mínimo
		// `POPOVER_VIEWPORT_MARGIN` (8px, ver AssistantBubble.tsx) respecto al
		// borde superior del viewport: el efecto de recorte debe empujar el
		// popover también hacia abajo cuando queda demasiado cerca del borde
		// superior, no solo hacia arriba cuando se sale por abajo. El efecto
		// debe sumar el faltante (8px) a los 6px iniciales, dejando `top` en
		// 14px.
		const popoverEl = container.querySelector(
			".doc-popover--rich",
		) as HTMLElement;
		expect(popoverEl.style.top).toBe("14px");
	});

	it("aria-expanded se mantiene sincronizado sin efecto imperativo al alternar entre dos citas", async () => {
		const user = userEvent.setup();
		const twoSources: SourceGroup[] = [
			...sources,
			{
				source: "decreto-456.pdf",
				title: "Decreto 456 de 2021",
				doc_type: "normativa",
				metadata: { doc_type: "normativa" },
				fragments: [
					{ index: 2, content: "Otro fragmento citado.", metadata: {} },
				],
			},
		];
		const onRate = vi.fn().mockResolvedValue(undefined);
		render(
			<AssistantBubble
				text="Una afirmación [doc1] y otra [doc2]."
				sources={twoSources}
				messageId="msg-1"
				isRated={false}
				onRate={onRate}
			/>,
		);

		const badge1 = screen.getByRole("button", { name: "Ver fuente 1" });
		const badge2 = screen.getByRole("button", { name: "Ver fuente 2" });

		// Evidencia empírica: ReactMarkdown (no memoizado, con `remarkPlugins`
		// recreado en cada render) vuelve a invocar `a()` en cada cambio de
		// `popover`, así que basta con leer `popoverRef.current` dentro de
		// `a()` para mantener `aria-expanded` al día, sin un efecto
		// imperativo que recorra el DOM.
		await user.click(badge1);
		expect(badge1).toHaveAttribute("aria-expanded", "true");
		expect(badge2).toHaveAttribute("aria-expanded", "false");

		await user.click(badge2);
		expect(badge1).toHaveAttribute("aria-expanded", "false");
		expect(badge2).toHaveAttribute("aria-expanded", "true");

		// Ambas referencias siguen siendo las mismas capturadas al inicio:
		// ninguna se desmontó/remontó durante los dos clicks.
		expect(badge1).toBe(screen.getByRole("button", { name: "Ver fuente 1" }));
		expect(badge2).toBe(screen.getByRole("button", { name: "Ver fuente 2" }));
	});
});

describe("AssistantBubble — imágenes Markdown como texto", () => {
	function expectNoImageResources() {
		expect(document.querySelector("img")).not.toBeInTheDocument();
		expect(
			document.querySelector('link[rel~="preload"][as="image"]'),
		).not.toBeInTheDocument();
	}

	it.each([
		["HTTPS", "https://imagenes.example.test/mapa.png"],
		["relativa", "/mapa.png"],
		["sin protocolo", "//imagenes.example.test/mapa.png"],
	])("conserva el alt sin crear recursos de imagen con URL %s", (_, url) => {
		const { container } = setup(`Antes ![Mapa de la playa](${url}) después.`);

		expectNoImageResources();
		expect(container.querySelector(".rag-prose")).toHaveTextContent(
			"Antes Mapa de la playa después.",
		);
	});

	it("omite la imagen sin alt sin inventar texto ni enlaces", () => {
		const { container } = setup(
			"Antes ![](https://imagenes.example.test/vacia.png) después.",
		);

		expectNoImageResources();
		expect(container.querySelector(".rag-prose")).toHaveTextContent(
			"Antes después.",
		);
		expect(screen.queryByRole("link")).not.toBeInTheDocument();
	});

	it("conserva el alt de una imagen enlazada como texto", () => {
		setup(
			"[![Detalle cartográfico](https://imagenes.example.test/mapa.png)](https://documentos.example.test/fallo)",
		);

		expectNoImageResources();
		expect(screen.getByText("Detalle cartográfico").closest("a")).toBeNull();
		expect(screen.queryByRole("link")).not.toBeInTheDocument();
	});

	it("mantiene el alt inline en párrafos y tablas junto a citas y enlaces", async () => {
		const user = userEvent.setup();
		const { container } = setup(
			"Antes ![Croquis de la costa](/croquis.png) después.\n\n" +
				"| Elemento | Referencia |\n| --- | --- |\n" +
				"| Playa | ![Mapa del sector](/sector.png) |\n\n" +
				"Evidencia [doc1]; [Sitio](https://documentos.example.test/ayuda).",
		);

		expectNoImageResources();
		const paragraph = container.querySelector(".rag-prose > p");
		expect(paragraph).toHaveTextContent("Antes Croquis de la costa después.");
		expect(paragraph?.querySelector("div, p, table")).toBeNull();
		expect(screen.getByRole("table")).toBeInTheDocument();
		expect(screen.getByRole("cell", { name: "Mapa del sector" })).toBeInTheDocument();
		expect(screen.getByText("Sitio").closest("a")).toBeNull();
		expect(screen.queryByRole("link")).not.toBeInTheDocument();
		await user.click(screen.getByRole("button", { name: "Ver fuente 1" }));
		expect(container.querySelector(".doc-popover-content--scroll")).toHaveTextContent(
			"Contenido del fragmento citado.",
		);
		expectNoImageResources();
	});

	it("no crea imágenes ni precargas en los estados comprobados del streaming", () => {
		const { container, rerender, onRate } = setup("Inicio");
		expectNoImageResources();
		for (const text of [
			"Inicio ![Mapa",
			"Inicio ![Mapa](/mapa.png)",
			"Inicio ![Mapa](/mapa.png) y ![Costa](https://imagenes.example.test/costa.png).",
		]) {
			rerender(
				<AssistantBubble
					text={text}
					sources={sources}
					messageId="msg-1"
					isRated={false}
					onRate={onRate}
				/>,
			);
			expectNoImageResources();
		}
		expect(container.querySelector(".rag-prose")).toHaveTextContent(
			"Inicio Mapa y Costa.",
		);
	});

	it("conserva etiquetas y Markdown del alt como texto sin reinterpretarlos", () => {
		const alt = '<b>Mapa</b> **costero** <script>alert("x")</script>';
		const { container } = setup(
			'![<b>Mapa</b> \\*\\*costero\\*\\* <script>alert("x")</script>](/mapa.png)',
		);

		expectNoImageResources();
		const prose = container.querySelector(".rag-prose");
		expect(prose).toHaveTextContent(alt);
		expect(prose?.querySelector("b, strong, script")).toBeNull();
	});

	it("mantiene HTML crudo como texto y bloquea protocolos inseguros en enlaces", () => {
		const { container } = setup(
			'<script>alert("x")</script>\n\n[Enlace no seguro](javascript:alert%281%29)',
		);
		const prose = container.querySelector(".rag-prose");

		expect(prose).toHaveTextContent('<script>alert("x")</script>');
		expect(prose?.querySelector("script")).toBeNull();
		expect(screen.getByText("Enlace no seguro").closest("a")).toBeNull();
	});
});

it("muestra enlaces explícitos y automáticos como texto durante las actualizaciones del mensaje", () => {
	const { container, onRate, rerender } = setup("[Ver documento](https://example.test");
	const prose = container.querySelector(".rag-prose");
	expect(prose?.querySelector("a")).toBeNull();

	rerender(
		<AssistantBubble
			text="[Ver documento](https://example.test) y https://example.test/fallo"
			sources={sources}
			messageId="msg-1"
			isRated={false}
			onRate={onRate}
		/>,
	);
	expect(prose).toHaveTextContent("Ver documento y https://example.test/fallo");
	expect(prose?.querySelector("a")).toBeNull();
});

it("conserva intactas las marcas en código inline, cercado e indentado", () => {
	const { container } = setup(
		"Evidencia [Doc01] y ejemplo ``[doc2]``.\n\n" +
			"~~~text\n[doc3]\n~~~\n\n    [doc4]",
	);

	expect([...container.querySelectorAll(".rag-prose code")].map((code) => code.textContent)).toEqual([
		"[doc2]",
		"[doc3]\n",
		"[doc4]\n",
	]);
	expect(screen.getByRole("button", { name: "Ver fuente 1" })).toBeEnabled();
	expect(screen.getByRole("button", { name: "1 fragmento citado" })).toBeInTheDocument();
	expect(screen.queryByRole("button", { name: /Fuente [234] no disponible/ })).not.toBeInTheDocument();
});

it("avisa solo tras el cierre si se cita un fragmento que sigue ausente", () => {
	const props = {
		text: "Evidencia [doc1] y referencia [doc99] [Doc099].",
		sources: [],
		messageId: "msg-1",
		isRated: false,
		onRate: vi.fn().mockResolvedValue(undefined),
	};
	const { rerender } = render(<AssistantBubble {...props} />);
	expect(screen.queryByText("1 cita sin fuente disponible.")).not.toBeInTheDocument();

	rerender(<AssistantBubble {...props} sources={sources} />);
	expect(screen.queryByText("1 cita sin fuente disponible.")).not.toBeInTheDocument();

	rerender(<AssistantBubble {...props} sources={sources} assistantVerified queryRoute="in_scope" />);
	expect(screen.getByText("1 cita sin fuente disponible.")).toBeInTheDocument();
	expect(screen.getByRole("button", { name: "1 fragmento citado" })).toBeInTheDocument();
});

it("mantiene como texto los enlaces del modelo con etiquetas de cita", () => {
	const { container } = setup(
		"[doc1](#docref-1) [Doc01](https://example.test/) " +
			"[doc1][referencia]\n\n[referencia]: #docref-1\n\n" +
			"Un ejemplo \\[doc1] y una entidad &#91;doc1].",
	);

	expect(container.querySelector(".rag-prose")).toHaveTextContent("Un ejemplo [doc1] y una entidad [doc1].");
	expect(screen.queryByRole("link")).not.toBeInTheDocument();
	expect(screen.queryByRole("button", { name: "Ver fuente 1" })).not.toBeInTheDocument();
	expect(screen.getByRole("button", { name: "1 fragmento consultado" })).toBeInTheDocument();
});

it("avisa de una cita ausente en una respuesta histórica recargada", () => {
	render(
		<AssistantBubble
			text="Respuesta archivada [doc99]."
			sources={[]}
			messageId="archived"
			isRated={false}
			assistantVerified={false}
			onRate={vi.fn()}
		/>,
	);

	expect(screen.getByText("1 cita sin fuente disponible.")).toBeInTheDocument();
	expect(screen.queryByRole("status")).not.toBeInTheDocument();
	expect(screen.getByText("Respuesta histórica sin procedencia registrada.")).toBeInTheDocument();
});

it.each(["needs_clarification", "out_of_scope", "conversation"] as const)(
	"omite el aviso de citas en la ruta %s",
	(queryRoute) => {
		render(
			<AssistantBubble
				text="Respuesta [doc99]."
				sources={[]}
				messageId="msg-1"
				isRated={false}
				assistantVerified
				queryRoute={queryRoute}
				onRate={vi.fn()}
			/>,
		);
		expect(screen.queryByText("1 cita sin fuente disponible.")).not.toBeInTheDocument();
	},
);

it("conserva una cita literal junto a una marca escrita con una entidad", () => {
	const { container } = setup("Ejemplo &#91;doc1] y evidencia [doc1].");

	expect(screen.getAllByRole("button", { name: "Ver fuente 1" })).toHaveLength(1);
	expect(container.querySelector(".rag-prose")).toHaveTextContent("Ejemplo [doc1] y evidencia 1.");
});

it.each([9, 1])("reconoce solo la cita literal tras la sangría junto a la entidad doc%i", (entity) => {
	const text = `Ejemplo &#91;doc${entity}] y evidencia\n   [doc1].`;
	const { container } = setup(text);

	expect(citedIndices(text)).toEqual(new Set([1]));
	expect(container.querySelector(".rag-prose")).toHaveTextContent(
		`Ejemplo [doc${entity}] y evidencia 1.`,
	);
	expect(screen.getAllByRole("button", { name: "Ver fuente 1" })).toHaveLength(1);
	expect(screen.getByRole("button", { name: "1 fragmento citado" })).toBeInTheDocument();
});

describe("AssistantBubble — alineación por línea de citas literales", () => {
	it.each([
		["espacio al final de la línea", "Ejemplo &#91;doc9] \n[doc1] fin", "Ejemplo [doc9]\n1 fin"],
		["espacio final y sangría", "Ejemplo &#91;doc9] \n   [doc1] fin", "Ejemplo [doc9]\n1 fin"],
		["prefijo > en cada línea", "> Ejemplo &#91;doc9]\n> [doc1] fin", "Ejemplo [doc9]\n1 fin"],
		["prefijo > anidado con sangría", "> > Ejemplo &#91;doc9]  \n> >   [doc1] fin", "Ejemplo [doc9]\n1 fin"],
	])("recupera la cita literal con %s", (_, text, visible) => {
		const { container } = setup(text);

		expect(citedIndices(text)).toEqual(new Set([1]));
		expect(container.querySelector(".rag-prose")).toHaveTextContent(visible, { normalizeWhitespace: false });
		expect(screen.getAllByRole("button", { name: "Ver fuente 1" })).toHaveLength(1);
		expect(screen.getByRole("button", { name: "1 fragmento citado" })).toBeInTheDocument();
	});

	it.each([
		["entidad primero, espacio final", "Ejemplo &#91;doc1] \n[doc1] fin", "Ejemplo [doc1]\n", " fin"],
		["cita literal primero, espacio final", "Evidencia [doc1] \n&#91;doc1] ejemplo", "Evidencia ", "\n[doc1] ejemplo"],
		["entidad primero, prefijo >", "> Ejemplo &#91;doc1]\n> [doc1] fin", "Ejemplo [doc1]\n", " fin"],
		["cita literal primero, prefijo >", "> Evidencia [doc1]\n> &#91;doc1] ejemplo", "Evidencia ", "\n[doc1] ejemplo"],
	])("con el mismo número, solo la cita literal abre la fuente: %s", (_, text, before, after) => {
		setup(text);

		expect(citedIndices(text)).toEqual(new Set([1]));
		expect(screen.getAllByRole("button", { name: "Ver fuente 1" })).toHaveLength(1);
		// El botón ocupa la posición de la cita literal; la entidad queda como texto.
		const badge = screen.getByRole("button", { name: "Ver fuente 1" });
		expect(badge.previousSibling?.textContent).toBe(before);
		expect(badge.nextSibling?.textContent).toBe(after);
		expect(screen.getByRole("button", { name: "1 fragmento citado" })).toBeInTheDocument();
	});

	it("deja como texto las marcas de un nodo cuya alineación es ambigua", () => {
		const text = "Ejemplo &#10;salto\n   [doc1] fin";
		const { container } = setup(text);

		expect(citedIndices(text)).toEqual(new Set());
		expect(container.querySelector(".rag-prose")).toHaveTextContent("[doc1] fin");
		expect(screen.queryByRole("button", { name: "Ver fuente 1" })).not.toBeInTheDocument();
		expect(screen.getByRole("button", { name: "1 fragmento consultado" })).toBeInTheDocument();
	});
});

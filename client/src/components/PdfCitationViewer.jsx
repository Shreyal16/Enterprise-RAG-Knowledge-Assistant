import { useCallback, useEffect, useMemo, useRef, useState } from "react";
import * as pdfjsLib from "pdfjs-dist";
import workerUrl from "pdfjs-dist/build/pdf.worker.min.mjs?url";
import {
  AlertTriangle,
  ChevronLeft,
  ChevronRight,
  Download,
  FileText,
  Maximize2,
  RotateCw,
  X,
  ZoomIn,
  ZoomOut,
} from "lucide-react";
import { getDocumentFileUrl } from "../services/api";

// Local Vite-bundled worker — ZERO external CDN requests
pdfjsLib.GlobalWorkerOptions.workerSrc = workerUrl;

const STOP_WORDS = new Set([
  "the", "and", "for", "that", "this", "with", "from", "are", "was", "were",
  "have", "has", "had", "not", "but", "into", "about", "after", "before",
  "each", "which", "their", "there", "been", "also", "such", "when", "where",
]);

/** Unicode NFKC normalize (maps fullwidth commas/colons/etc. to ASCII) and strip whitespace/punct. */
function compactAlnum(str) {
  return (str || "")
    .normalize("NFKC")
    .toLowerCase()
    .replace(/[^a-z0-9]+/g, "");
}

function extractMatchTokens(excerpt) {
  if (!excerpt) return new Set();
  const words = excerpt
    .normalize("NFKC")
    .toLowerCase()
    .replace(/[^a-z0-9-]+/g, " ")
    .split(/\s+/)
    .filter((w) => w.length >= 3 && !STOP_WORDS.has(w));
  return new Set(words);
}

/**
 * Transform an OCR image-pixel point (x, y) recorded at `ocrMeta.page_rotation`
 * and `(image_width, image_height)` into the current PDF.js canvas viewport pixels,
 * accounting for rendering scale, intrinsic PDF /Rotate, and any user rotation delta.
 *
 * Both pypdfium2 `page.render(scale=...)` and pdf.js `page.getViewport({ scale })`
 * apply the PDF's intrinsic /Rotate with a top-left origin.
 */
export function transformOcrPointToViewport(x, y, ocrMeta, viewport) {
  const imgW = Number(ocrMeta.image_width) || 1;
  const imgH = Number(ocrMeta.image_height) || 1;
  const nx = Math.max(0, Math.min(1, Number(x) / imgW));
  const ny = Math.max(0, Math.min(1, Number(y) / imgH));

  const ocrRot = ((Number(ocrMeta.page_rotation) || 0) % 360 + 360) % 360;
  const vpRot = ((Number(viewport.rotation) || 0) % 360 + 360) % 360;
  const delta = ((vpRot - ocrRot) % 360 + 360) % 360;

  let rx = nx;
  let ry = ny;
  if (delta === 90) {
    rx = 1 - ny;
    ry = nx;
  } else if (delta === 180) {
    rx = 1 - nx;
    ry = 1 - ny;
  } else if (delta === 270) {
    rx = ny;
    ry = 1 - nx;
  }

  return [rx * viewport.width, ry * viewport.height];
}

function buildOcrOverlays(ocrHighlight, viewport) {
  if (!ocrHighlight?.available || !ocrHighlight.regions?.length) return [];
  if (!ocrHighlight.image_width || !ocrHighlight.image_height) return [];

  const overlays = [];
  for (const region of ocrHighlight.regions) {
    let rawPoly = Array.isArray(region.polygon) && region.polygon.length >= 4
      ? region.polygon.slice(0, 4)
      : null;

    if (!rawPoly && Array.isArray(region.bbox) && region.bbox.length === 4) {
      const [x0, y0, x1, y1] = region.bbox;
      rawPoly = [
        [x0, y0],
        [x1, y0],
        [x1, y1],
        [x0, y1],
      ];
    }
    if (!rawPoly) continue;

    const pts = rawPoly.map(([px, py]) =>
      transformOcrPointToViewport(px, py, ocrHighlight, viewport)
    );
    const xs = pts.map((p) => p[0]);
    const ys = pts.map((p) => p[1]);
    overlays.push({
      kind: "ocr_bbox",
      pointsAttr: pts.map(([vx, vy]) => `${vx.toFixed(1)},${vy.toFixed(1)}`).join(" "),
      topY: Math.min(...ys),
      leftX: Math.min(...xs),
      text: region.text || "",
      confidence: region.confidence,
    });
  }
  return overlays;
}

/**
 * Group pdf.js text items into horizontal lines for digital PDF text-layer highlighting.
 */
function computeTextLayerBoxes(items, viewport, scale, rawExcerpt) {
  if (!rawExcerpt || !items?.length) return [];

  const cleanExcerpt = rawExcerpt.replace(/^…|…$/g, "").trim();
  const compactExcerpt = compactAlnum(cleanExcerpt);
  const excerptTokens = extractMatchTokens(cleanExcerpt);
  if (!compactExcerpt && !excerptTokens.size) return [];

  const geomItems = [];
  for (const item of items) {
    const str = (item.str || "").trim();
    if (!str) continue;
    const tx = pdfjsLib.Util.transform(viewport.transform, item.transform);
    const h = Math.max(Math.hypot(tx[2], tx[3]), (item.height || 10) * scale);
    const w = Math.max((item.width || 12) * scale, 10);
    const x = tx[4];
    const y = tx[5] - h * 0.85;
    geomItems.push({
      str,
      compact: compactAlnum(str),
      x,
      y,
      w,
      h,
      midY: y + h * 0.5,
    });
  }

  const lines = [];
  for (const g of geomItems) {
    let line = lines.find((ln) => Math.abs(ln.midY - g.midY) <= Math.max(4, g.h * 0.6));
    if (!line) {
      line = { midY: g.midY, items: [] };
      lines.push(line);
    }
    line.items.push(g);
  }

  const boxes = [];
  for (const line of lines) {
    line.items.sort((a, b) => a.x - b.x);
    const lineCompact = line.items.map((i) => i.compact).join("");

    let lineMatches = false;
    if (lineCompact.length >= 10 && compactExcerpt.includes(lineCompact)) {
      lineMatches = true;
    } else if (lineCompact.length >= 12) {
      const shingleLen = Math.min(14, lineCompact.length);
      for (let i = 0; i <= lineCompact.length - shingleLen; i += 4) {
        const sh = lineCompact.slice(i, i + shingleLen);
        if (sh.length >= 10 && compactExcerpt.includes(sh)) {
          lineMatches = true;
          break;
        }
      }
    }

    if (lineMatches) {
      const minX = line.items[0].x;
      const maxX = Math.max(...line.items.map((i) => i.x + i.w));
      const minY = Math.min(...line.items.map((i) => i.y));
      const maxY = Math.max(...line.items.map((i) => i.y + i.h));
      boxes.push({
        kind: "text_layer",
        x: minX - 2,
        y: minY - 1,
        w: maxX - minX + 4,
        h: maxY - minY + 2,
        topY: minY - 1,
      });
      continue;
    }

    for (const g of line.items) {
      const isDirectSub = g.compact.length >= 4 && compactExcerpt.includes(g.compact);
      let isTokenHit = false;
      if (!isDirectSub && excerptTokens.size > 0) {
        const itemWords = g.str
          .normalize("NFKC")
          .toLowerCase()
          .replace(/[^a-z0-9-]+/g, " ")
          .split(/\s+/);
        isTokenHit = itemWords.some((w) => w.length >= 3 && excerptTokens.has(w));
      }
      if (isDirectSub || isTokenHit) {
        boxes.push({ kind: "text_layer", x: g.x, y: g.y, w: g.w, h: g.h, topY: g.y });
      }
    }
  }

  return boxes;
}

function TextExcerptHighlight({ text, excerpt }) {
  const rendered = useMemo(() => {
    if (!text) return null;
    if (!excerpt) return text;
    const cleanExcerpt = excerpt.replace(/^…|…$/g, "").trim();
    const snippet = cleanExcerpt.slice(0, 60);
    if (snippet.length >= 12) {
      const idx = text.toLowerCase().indexOf(snippet.toLowerCase());
      if (idx !== -1) {
        const end = Math.min(text.length, idx + cleanExcerpt.length);
        return (
          <>
            {text.slice(0, idx)}
            <mark className="rounded bg-amber-400/30 px-0.5 text-amber-100 ring-1 ring-amber-400/50">
              {text.slice(idx, end)}
            </mark>
            {text.slice(end)}
          </>
        );
      }
    }
    const tokens = extractMatchTokens(cleanExcerpt);
    if (!tokens.size) return text;
    const parts = text.split(/([A-Za-z0-9-]+)/);
    return parts.map((part, i) =>
      tokens.has(part.toLowerCase()) ? (
        <mark key={i} className="rounded bg-amber-400/25 px-0.5 text-amber-100">
          {part}
        </mark>
      ) : (
        <span key={i}>{part}</span>
      )
    );
  }, [text, excerpt]);

  return (
    <pre className="whitespace-pre-wrap break-words font-mono text-xs leading-relaxed text-slate-200">
      {rendered}
    </pre>
  );
}

export default function PdfCitationViewer({ workspaceId, citation, onClose }) {
  const canvasRef = useRef(null);
  const viewerBodyRef = useRef(null);
  const pdfDocRef = useRef(null);
  const renderTaskRef = useRef(null);

  const [numPages, setNumPages] = useState(0);
  const [pageNumber, setPageNumber] = useState(citation?.page_number || 1);
  const [scale, setScale] = useState(null); // null -> auto fit-to-width on load
  const [extraRotation, setExtraRotation] = useState(0); // user CW rotation offset (0/90/180/270)
  const [loading, setLoading] = useState(false);
  const [error, setError] = useState(null);
  const [ocrOverlays, setOcrOverlays] = useState([]);
  const [textBoxes, setTextBoxes] = useState([]);
  const [activeStrategy, setActiveStrategy] = useState("none"); // ocr_bbox | text_layer | unavailable | none
  const [strategyNote, setStrategyNote] = useState(null);
  const [canvasSize, setCanvasSize] = useState({ width: 0, height: 0 });
  const [textContent, setTextContent] = useState(null);

  const fileUrl = citation ? getDocumentFileUrl(workspaceId, citation.document_id) : null;
  const docName = citation?.document_name || "Document";
  const lowerName = docName.toLowerCase();
  const isPdf = lowerName.endsWith(".pdf");
  const isText = lowerName.endsWith(".txt") || lowerName.endsWith(".md");
  const citedPage = citation?.page_number || 1;

  const computeFitScale = useCallback(async (doc, targetPage, rotDelta = 0) => {
    try {
      const page = await doc.getPage(targetPage);
      const effectiveRot = ((page.rotate || 0) + rotDelta) % 360;
      const baseVp = page.getViewport({ scale: 1.0, rotation: effectiveRot });
      const bodyEl = viewerBodyRef.current;
      const availableW = bodyEl && bodyEl.clientWidth > 120 ? bodyEl.clientWidth - 44 : 440;
      const fitted = Math.min(1.15, Math.max(0.55, availableW / baseVp.width));
      return Number(fitted.toFixed(2));
    } catch {
      return 0.8;
    }
  }, []);

  const handleFitWidth = async () => {
    if (!pdfDocRef.current) return;
    const fitted = await computeFitScale(pdfDocRef.current, pageNumber, extraRotation);
    setScale(fitted);
  };

  const handleRotateCw = async () => {
    const nextRot = (extraRotation + 90) % 360;
    setExtraRotation(nextRot);
    if (pdfDocRef.current) {
      const fitted = await computeFitScale(pdfDocRef.current, pageNumber, nextRot);
      setScale(fitted);
    }
  };

  // Load document whenever citation changes
  useEffect(() => {
    if (!citation || !fileUrl) return;
    let cancelled = false;

    setError(null);
    setOcrOverlays([]);
    setTextBoxes([]);
    setActiveStrategy("none");
    setStrategyNote(null);
    setTextContent(null);
    setNumPages(0);
    setScale(null);
    setExtraRotation(0);
    setPageNumber(citedPage);

    const load = async () => {
      setLoading(true);
      try {
        if (pdfDocRef.current) {
          try {
            await pdfDocRef.current.destroy();
          } catch {
            // ignore destroy race
          }
          pdfDocRef.current = null;
        }

        if (isPdf) {
          const resp = await fetch(fileUrl, { credentials: "include" });
          if (!resp.ok) throw new Error(`Unable to fetch PDF (HTTP ${resp.status})`);
          const data = await resp.arrayBuffer();
          if (cancelled) return;
          const doc = await pdfjsLib.getDocument({ data }).promise;
          if (cancelled) {
            doc.destroy();
            return;
          }
          pdfDocRef.current = doc;
          const safePage = Math.max(1, Math.min(citedPage, doc.numPages));
          const fit = await computeFitScale(doc, safePage, 0);
          if (cancelled) return;
          setNumPages(doc.numPages);
          setPageNumber(safePage);
          setScale(fit);
        } else if (isText) {
          const resp = await fetch(fileUrl, { credentials: "include" });
          if (!resp.ok) throw new Error(`Unable to fetch document text (HTTP ${resp.status})`);
          const txt = await resp.text();
          if (!cancelled) setTextContent(txt);
        }
      } catch (err) {
        if (!cancelled) setError(err?.message || "Failed to load cited document.");
      } finally {
        if (!cancelled) setLoading(false);
      }
    };

    load();
    return () => {
      cancelled = true;
    };
  }, [citation?.document_id, citation?.chunk_id, fileUrl, isPdf, isText, citedPage, computeFitScale]);

  useEffect(() => {
    return () => {
      if (renderTaskRef.current) {
        try {
          renderTaskRef.current.cancel();
        } catch {
          // ignore
        }
      }
      if (pdfDocRef.current) {
        pdfDocRef.current.destroy().catch(() => {});
        pdfDocRef.current = null;
      }
    };
  }, []);

  // Render active PDF page + select per-page highlight strategy (ocr_bbox vs text_layer vs unavailable)
  useEffect(() => {
    const doc = pdfDocRef.current;
    if (!isPdf || !doc || !numPages || !scale || !canvasRef.current) return;
    let cancelled = false;

    const renderPage = async () => {
      try {
        if (renderTaskRef.current) {
          try {
            renderTaskRef.current.cancel();
          } catch {
            // ignore
          }
          renderTaskRef.current = null;
        }
        const safePage = Math.max(1, Math.min(pageNumber, doc.numPages));
        const page = await doc.getPage(safePage);
        if (cancelled) return;

        const effectiveRot = ((page.rotate || 0) + extraRotation) % 360;
        const viewport = page.getViewport({ scale, rotation: effectiveRot });
        const canvas = canvasRef.current;
        if (!canvas) return;
        const ctx = canvas.getContext("2d");
        canvas.width = Math.floor(viewport.width);
        canvas.height = Math.floor(viewport.height);
        setCanvasSize({ width: canvas.width, height: canvas.height });

        const task = page.render({ canvasContext: ctx, viewport });
        renderTaskRef.current = task;
        await task.promise;
        renderTaskRef.current = null;
        if (cancelled) return;

        if (safePage !== citedPage) {
          setOcrOverlays([]);
          setTextBoxes([]);
          setActiveStrategy("none");
          setStrategyNote(null);
          return;
        }

        // Per-page highlighting strategy:
        // 1. OCR bounding boxes (for scanned/OCR PDF pages with saved coordinates)
        const ocrHl = citation?.ocr_highlight;
        const ocrPageMatches =
          !ocrHl?.page_number || Number(ocrHl.page_number) === Number(safePage);

        if (
          ocrHl?.available &&
          ocrPageMatches &&
          Array.isArray(ocrHl.regions) &&
          ocrHl.regions.length > 0 &&
          ocrHl.image_width > 0 &&
          ocrHl.image_height > 0
        ) {
          const polys = buildOcrOverlays(ocrHl, viewport);
          setTextBoxes([]);
          setOcrOverlays(polys);
          setActiveStrategy("ocr_bbox");
          setStrategyNote(
            `OCR coordinate highlights (${polys.length} region${polys.length === 1 ? "" : "s"} via ${ocrHl.engine || "rapidocr"}, page rot ${ocrHl.page_rotation ?? 0}°)`
          );
          if (polys.length > 0 && viewerBodyRef.current) {
            const firstTop = Math.min(...polys.map((p) => p.topY));
            viewerBodyRef.current.scrollTo({
              top: Math.max(0, firstTop - 60),
              behavior: "smooth",
            });
          }
          return;
        }

        // 2. Embedded PDF text-layer matching (for digital PDF pages)
        const tc = await page.getTextContent();
        if (cancelled) return;
        const hasText = tc.items && tc.items.some((it) => (it.str || "").trim().length > 0);
        if (hasText && citation?.quoted_excerpt) {
          const boxes = computeTextLayerBoxes(tc.items, viewport, scale, citation.quoted_excerpt);
          setOcrOverlays([]);
          setTextBoxes(boxes);
          setActiveStrategy("text_layer");
          setStrategyNote(
            boxes.length > 0
              ? `Digital PDF text-layer highlights (${boxes.length} match${boxes.length === 1 ? "" : "es"}).`
              : "Digital PDF text layer present, but no exact excerpt substring matched."
          );
          if (boxes.length > 0 && viewerBodyRef.current) {
            const firstTop = Math.min(...boxes.map((b) => b.topY));
            viewerBodyRef.current.scrollTo({
              top: Math.max(0, firstTop - 60),
              behavior: "smooth",
            });
          }
          return;
        }

        // 3. Honest fallback when neither OCR coordinates nor text layer exist
        setOcrOverlays([]);
        setTextBoxes([]);
        setActiveStrategy("unavailable");
        setStrategyNote(
          ocrHl?.reason ||
            "OCR bounding-box coordinates are unavailable for this scanned page. Re-index the document to generate coordinate highlights."
        );
      } catch (err) {
        if (err?.name !== "RenderingCancelledException" && !cancelled) {
          setError(err?.message || "PDF rendering error.");
        }
      }
    };

    renderPage();
    return () => {
      cancelled = true;
    };
  }, [isPdf, numPages, pageNumber, scale, extraRotation, citedPage, citation]);

  if (!citation) return null;

  return (
    <aside className="flex h-full w-full flex-col border-l border-slate-800 bg-slate-900/95">
      {/* Header */}
      <div className="flex items-start justify-between gap-2 border-b border-slate-800 px-4 py-3">
        <div className="min-w-0">
          <div className="flex flex-wrap items-center gap-2">
            <span className="rounded bg-indigo-500/20 px-1.5 py-0.5 font-mono text-[11px] font-semibold text-indigo-300 ring-1 ring-indigo-500/40">
              {citation.citation_id}
            </span>
            <h3 className="truncate text-sm font-semibold text-slate-100" title={docName}>
              {docName}
            </h3>
          </div>
          <div className="mt-1 flex flex-wrap items-center gap-2 text-[11px] text-slate-400">
            <span>
              {citation.page_number ? `Cited Page ${citation.page_number}` : "Source Passage"}
              {citation.section_heading ? ` • ${citation.section_heading}` : ""}
            </span>
            {activeStrategy === "ocr_bbox" && (
              <span
                data-strategy-badge="ocr_bbox"
                className="rounded-full bg-amber-500/15 px-2 py-0.5 text-[10px] font-medium text-amber-300 ring-1 ring-amber-500/35"
              >
                OCR Regions ({ocrOverlays.length})
              </span>
            )}
            {activeStrategy === "text_layer" && (
              <span
                data-strategy-badge="text_layer"
                className="rounded-full bg-emerald-500/15 px-2 py-0.5 text-[10px] font-medium text-emerald-300 ring-1 ring-emerald-500/35"
              >
                Text Layer ({textBoxes.length})
              </span>
            )}
            {activeStrategy === "unavailable" && (
              <span
                data-strategy-badge="unavailable"
                className="rounded-full bg-rose-500/15 px-2 py-0.5 text-[10px] font-medium text-rose-300 ring-1 ring-rose-500/35"
              >
                No Coordinates
              </span>
            )}
          </div>
        </div>
        <div className="flex shrink-0 items-center gap-1">
          {fileUrl && (
            <a
              href={fileUrl}
              target="_blank"
              rel="noreferrer"
              title="Open / Download original PDF"
              className="rounded-md border border-slate-700 p-1.5 text-slate-300 hover:bg-slate-800"
            >
              <Download className="h-3.5 w-3.5" />
            </a>
          )}
          <button
            type="button"
            onClick={onClose}
            aria-label="Close citation viewer"
            className="rounded-md border border-slate-700 p-1.5 text-slate-300 hover:bg-slate-800"
          >
            <X className="h-3.5 w-3.5" />
          </button>
        </div>
      </div>

      {/* Quoted excerpt banner */}
      {citation.quoted_excerpt && (
        <div className="border-b border-slate-800 bg-amber-500/5 px-4 py-2.5 text-xs">
          <div className="mb-1 text-[10px] font-semibold uppercase tracking-wider text-amber-300">
            Verified Source Excerpt
          </div>
          <p className="leading-relaxed text-slate-200">{citation.quoted_excerpt}</p>
        </div>
      )}

      {/* Honest warning when scanned PDF has no OCR coordinates */}
      {activeStrategy === "unavailable" && (
        <div className="flex items-start gap-2 border-b border-amber-500/30 bg-amber-500/10 px-4 py-2 text-[11px] text-amber-200">
          <AlertTriangle className="mt-0.5 h-3.5 w-3.5 shrink-0" />
          <span>{strategyNote}</span>
        </div>
      )}

      {/* PDF Controls */}
      {isPdf && numPages > 0 && (
        <div className="flex items-center justify-between border-b border-slate-800 bg-slate-950/60 px-3 py-2 text-xs text-slate-300">
          <div className="flex items-center gap-1.5">
            <button
              type="button"
              onClick={() => setPageNumber((p) => Math.max(1, p - 1))}
              disabled={pageNumber <= 1}
              className="rounded border border-slate-700 p-1 hover:bg-slate-800 disabled:opacity-40"
              aria-label="Previous page"
            >
              <ChevronLeft className="h-3.5 w-3.5" />
            </button>
            <span className="px-1 font-mono text-[11px]">
              p. {pageNumber} / {numPages}
            </span>
            <button
              type="button"
              onClick={() => setPageNumber((p) => Math.min(numPages, p + 1))}
              disabled={pageNumber >= numPages}
              className="rounded border border-slate-700 p-1 hover:bg-slate-800 disabled:opacity-40"
              aria-label="Next page"
            >
              <ChevronRight className="h-3.5 w-3.5" />
            </button>
            {pageNumber !== citedPage && (
              <button
                type="button"
                onClick={() => setPageNumber(citedPage)}
                className="ml-1 rounded bg-amber-500/15 px-2 py-0.5 text-[10px] font-medium text-amber-300 ring-1 ring-amber-500/30 hover:bg-amber-500/25"
              >
                Jump to p.{citedPage}
              </button>
            )}
          </div>
          <div className="flex items-center gap-1">
            <button
              type="button"
              onClick={handleRotateCw}
              title="Rotate page 90° clockwise"
              aria-label="Rotate clockwise"
              className="rounded border border-slate-700 p-1 hover:bg-slate-800"
            >
              <RotateCw className="h-3 w-3" />
            </button>
            <button
              type="button"
              onClick={handleFitWidth}
              title="Fit page width"
              aria-label="Fit width"
              className="rounded border border-slate-700 p-1 hover:bg-slate-800"
            >
              <Maximize2 className="h-3 w-3" />
            </button>
            <button
              type="button"
              onClick={() => setScale((s) => Math.max(0.5, Number(((s || 0.8) - 0.1).toFixed(2))))}
              className="rounded border border-slate-700 p-1 hover:bg-slate-800"
              aria-label="Zoom out"
            >
              <ZoomOut className="h-3.5 w-3.5" />
            </button>
            <span className="w-10 text-center font-mono text-[11px]">
              {scale ? `${Math.round(scale * 100)}%` : "Fit"}
            </span>
            <button
              type="button"
              onClick={() => setScale((s) => Math.min(2.2, Number(((s || 0.8) + 0.1).toFixed(2))))}
              className="rounded border border-slate-700 p-1 hover:bg-slate-800"
              aria-label="Zoom in"
            >
              <ZoomIn className="h-3.5 w-3.5" />
            </button>
          </div>
        </div>
      )}

      {/* Viewer body */}
      <div ref={viewerBodyRef} className="flex-1 overflow-auto bg-slate-950 p-4">
        {loading && (
          <div className="flex h-40 items-center justify-center text-xs text-slate-400">
            Rendering local document preview…
          </div>
        )}
        {error && (
          <div className="rounded-lg border border-rose-500/40 bg-rose-500/10 p-3 text-xs text-rose-200">
            {error}
          </div>
        )}

        {!loading && !error && isPdf && numPages > 0 && (
          <div className="mx-auto w-fit rounded border border-slate-700 bg-white shadow-lg">
            <div
              className="relative"
              data-highlight-strategy={activeStrategy}
              style={{ width: canvasSize.width || "auto", height: canvasSize.height || "auto" }}
            >
              <canvas ref={canvasRef} className="block" />

              {/* OCR coordinate-based polygon overlays (scanned PDFs & rotated pages) */}
              {ocrOverlays.length > 0 && canvasSize.width > 0 && (
                <svg
                  className="pointer-events-none absolute inset-0"
                  width={canvasSize.width}
                  height={canvasSize.height}
                  viewBox={`0 0 ${canvasSize.width} ${canvasSize.height}`}
                >
                  {ocrOverlays.map((poly, idx) => (
                    <polygon
                      key={idx}
                      points={poly.pointsAttr}
                      data-highlight-box="true"
                      data-highlight-strategy="ocr_bbox"
                      fill="rgba(251, 191, 36, 0.30)"
                      stroke="rgba(217, 119, 6, 0.78)"
                      strokeWidth="1.25"
                    >
                      {poly.text ? (
                        <title>
                          {poly.text}
                          {typeof poly.confidence === "number"
                            ? ` (OCR conf ${(poly.confidence * 100).toFixed(1)}%)`
                            : ""}
                        </title>
                      ) : null}
                    </polygon>
                  ))}
                </svg>
              )}

              {/* Digital PDF text-layer rectangular overlays */}
              {textBoxes.map((box, idx) => (
                <div
                  key={idx}
                  aria-hidden="true"
                  data-highlight-box="true"
                  data-highlight-strategy="text_layer"
                  className="pointer-events-none absolute rounded-sm bg-amber-300/35 ring-1 ring-amber-400/60"
                  style={{
                    left: `${box.x}px`,
                    top: `${box.y}px`,
                    width: `${box.w}px`,
                    height: `${box.h}px`,
                  }}
                />
              ))}
            </div>
          </div>
        )}

        {!loading && !error && isText && textContent !== null && (
          <div className="rounded-lg border border-slate-800 bg-slate-900/70 p-4">
            <TextExcerptHighlight text={textContent} excerpt={citation.quoted_excerpt} />
          </div>
        )}

        {!loading && !error && !isPdf && !isText && (
          <div className="rounded-lg border border-slate-800 bg-slate-900/70 p-5 text-center text-xs text-slate-300">
            <FileText className="mx-auto mb-2 h-8 w-8 text-slate-500" />
            <p>Inline page rendering is available for PDF, TXT, and Markdown files.</p>
            <p className="mt-1 text-slate-400">
              Review the verified source excerpt above or download the original document.
            </p>
          </div>
        )}
      </div>

      {/* Footer note */}
      <div className="border-t border-slate-800 bg-slate-900/80 px-4 py-2 text-[10px] text-slate-500">
        {isPdf ? "Rendered offline via bundled pdfjs-dist worker • " : "Rendered offline • "}
        {strategyNote || "Original PDF never modified on disk."}
      </div>
    </aside>
  );
}

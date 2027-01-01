"use strict";

// The immutable collection ID is zero-based internally.
function numberedCurve(id, name) {
    return `[${Number(id) + 1}] ${name}`;
}

// One measured key outside the axes, shared by live plots and both exports.
// The first line ends before the controls. Later lines use the full width.
function lightCaption(ctx, chart, width, controls = 0, maxRows = Infinity) {
    const traces = chart.traces.filter(t => !chart.hidden.has(t.id));
    const title = chart.panelTitle;
    const custom = title && title !== traces[0]?.group?.title && !chart.traces.some(t => t.name === title);
    const axis = chart.frame.labels.y?.title ?? "";
    const items = [{text: [custom && title, axis].filter(Boolean).join(" · "), bold: true}];
    if (!traces.length) items.push({text: "No visible curves"});
    else if (!controls || chart.showLegend) {
        for (const trace of traces) items.push({trace, text: numberedCurve(trace.id, trace.name.replace(/^Integral · /, ""))});
    }
    const size = controls ? 13 : 15;
    const step = size + 7, start = controls ? 15 : 13;
    const normal = size + "px system-ui, sans-serif";
    const cells = [];
    let x = 8, row = 0;
    for (const {text, trace, bold} of items) {
        const font = (bold ? "600 " : "") + normal;
        ctx.font = font;
        const indent = trace ? 22 : 0;
        const measure = label => ctx.measureText(label).width + indent;
        if (x + measure(text) > width - 8 - (row ? 0 : controls) && (x > 8 || (!row && controls))) {
            ++row;
            x = 8;
        }
        // Split even unusually long user titles or units without compressing glyphs.
        let rest = text;
        while (rest && row < maxRows) {
            let label = rest;
            const chars = Array.from(rest);
            while (chars.length > 1 && x + measure(label) > width - 8) {
                chars.pop();
                label = chars.join("");
            }
            if (label !== rest && label.lastIndexOf(" ") > 0) label = label.slice(0, label.lastIndexOf(" "));
            cells.push({font, label, trace, width: measure(label), x, y: start + step * row});
            rest = rest.slice(label.length).trimStart();
            x += measure(label) + 18;
            if (rest) { x = 8; ++row; }
        }
        if (row >= maxRows) break;
    }
    // Bound the live key without silently losing series. Print has no row cap.
    const overflow = row >= maxRows;
    if (overflow) {
        const y = start + step * (maxRows - 1);
        ctx.font = normal;
        const label = traces.length + " curves · Manage traces…";
        const right = width - 8 - ctx.measureText(label).width;
        while (cells.length && cells.at(-1).y === y &&
               cells.at(-1).x + ctx.measureText(cells.at(-1).label).width + 36 > right) cells.pop();
        cells.push({font: normal, label, x: right, y});
    }
    const height = start + step * Math.min(row, maxRows - 1) + 16;
    const legend = cells.filter(cell => cell.trace);
    return {height, legend, overflow, paint(ink, foreground) {
        ink.save();
        ink.textAlign = "left";
        ink.textBaseline = "middle";
        for (const {font, label, trace, x, y} of cells) {
            if (trace) {
                ink.strokeStyle = ink.fillStyle = trace.color;
                ink.lineWidth = 2;
                ink.beginPath();
                if (trace.connected) {
                    ink.moveTo(x, y);
                    ink.lineTo(x + 16, y);
                    ink.stroke();
                }
                if (trace.points) {
                    ink.beginPath();
                    ink.arc(x + 8, y, 3.5, 0, Math.PI * 2);
                    ink.fill();
                }
            }
            ink.fillStyle = foreground;
            ink.font = font;
            ink.fillText(label, x + (trace ? 22 : 0), y);
        }
        ink.restore();
    }};
}

// Match the canvas layout, including wrapped keys, without painting controls
// into figure exports. Retain the focused button across camera redraws.
function syncLightKey(chart, cells) {
    const node = chart.frame.node;
    const buttons = node.querySelectorAll(".light-key");
    cells.forEach(({trace, x, y, width}, i) => {
        let button = buttons[i];
        if (!button) {
            button = document.createElement("button");
            button.type = "button";
            button.className = "light-key";
            node.append(button);
        }
        button.dataset.source = trace.id;
        button.title = `Use ${numberedCurve(trace.id, trace.name)} for periodicity`;
        button.setAttribute("aria-label", button.title);
        button.setAttribute("aria-pressed", trace.id === chart.selectedTrace);
        Object.assign(button.style, {left: x - 3 + "px", top: y - 10 + "px", width: width + 6 + "px"});
    });
    for (let i = cells.length; i < buttons.length; ++i) buttons[i].remove();
}

function lightPlotOptions(error, signal) {
    return {
        axisFont: "12px system-ui, sans-serif",
        caption(chart, width, height) {
            const f = chart.frame;
            const tools = width - f.toolbar.offsetLeft + 6;
            if (chart.readout) chart.readout.style.right = tools + "px";
            const key = lightCaption(f.ink, chart, width, tools,
                Math.max(2, Math.floor((height - 120) / 20)));
            chart.legend = key.legend;
            syncLightKey(chart, key.legend);
            chart.legendOverflow = key.overflow;
            f.node.setAttribute("aria-label", [chart.panelTitle, f.labels.y.title,
                ...chart.traces.filter(t => !chart.hidden.has(t.id)).map(t => t.name)].filter(Boolean).join(" · "));
            return key;
        },
        download(node) {
            const chart = node.scientificPlot;
            exportLightFigure([{chart}], 1, "png", false, signal).catch(error);
        },
    };
}

function lightRows(keys, columns) {
    const rows = [];
    let height = 0;
    for (let i = 0; i < keys.length; i += columns) {
        const key = Math.max(...keys.slice(i, i + columns).map(k => k.height));
        const first = i === 0, last = i + columns >= keys.length;
        const size = key + 308 + (first ? 34 : 0) + (last ? 34 : 0);
        rows.push({offset: height, size, key, first, last});
        height += size;
    }
    return {rows, height};
}

// Replay the Canvas 2D renderer at publication resolution. No viewport crops,
// interactive overlay, DOM screenshots, scientific requests or live camera edits.
function paintLightTile(ctx, {chart}, width, row, caption, white) {
    const height = row.size - 8;
    const styles = getComputedStyle(chart.frame.node);
    const colors = white ? {surface: "#fff", foreground: "#20242a", muted: "#424952",
        outline: "#676f7a", "plot-grid": "#dfe3e8"} : Object.fromEntries(
        ["surface", "foreground", "muted", "plot-grid", "outline"].map(k => [k, styles.getPropertyValue("--" + k).trim()]));
    const frame = Object.assign(Object.create(PlotFrame.prototype), {
        width, height, colors, ink: ctx, options: {externalTitle: true, axisFont: "14px system-ui, sans-serif"},
        hideTop: !row.first, hideBottom: !row.last, toolbar: {offsetLeft: 0},
        range: chart.frame.range, labels: chart.frame.labels,
        errorOpacity: white ? .5 : parseFloat(styles.getPropertyValue("--plot-error-opacity")),
    });
    const plot = Object.assign(Object.create(LinePlot.prototype), {
        frame, caption, traces: chart.traces, hidden: chart.hidden, selectedTrace: chart.selectedTrace,
    });
    ctx.save();
    ctx.fillStyle = colors.surface;
    ctx.fillRect(0, 0, width, height);
    frame.rect = {left: 80, right: width - 16, top: row.key + (row.first ? 36 : 4),
        bottom: height - (row.last ? 44 : 10)};
    frame.x = frame.axis("x");
    frame.y = frame.axis("y");
    frame.drawAxes();
    plot.paint(frame);
    ctx.restore();
}

// Embed the opaque RGB canvas with lossless compression on a single PDF page.
// Byte offsets count the binary stream as well as the ASCII object headers.
async function lightFigurePdf(canvas, width, height) {
    const ctx = canvas.getContext("2d");
    const compressor = new CompressionStream("deflate");
    const compressed = new Response(compressor.readable).blob();
    const writer = compressor.writable.getWriter();
    for (let y = 0; y < canvas.height; y += 128) {
        const {data} = ctx.getImageData(0, y, canvas.width, Math.min(128, canvas.height - y));
        const rgb = new Uint8Array(data.length / 4 * 3);
        for (let i = 0, j = 0; i < data.length; i += 4) {
            rgb[j++] = data[i];
            rgb[j++] = data[i + 1];
            rgb[j++] = data[i + 2];
        }
        await writer.write(rgb);
    }
    await writer.close();
    const image = await compressed;
    const parts = [], offsets = [0];
    let length = 0;
    function append(value) {
        parts.push(value);
        length += typeof value === "string" ? value.length : value.size;
    }
    function object(body) {
        offsets.push(length);
        append(`${offsets.length - 1} 0 obj\n${body}`);
    }
    append("%PDF-1.4\n");
    object("<< /Type /Catalog /Pages 2 0 R >>\nendobj\n");
    object("<< /Type /Pages /Kids [3 0 R] /Count 1 >>\nendobj\n");
    object(`<< /Type /Page /Parent 2 0 R /MediaBox [0 0 ${width} ${height}] ` +
        "/Resources << /XObject << /Figure 4 0 R >> >> /Contents 5 0 R >>\nendobj\n");
    object(`<< /Type /XObject /Subtype /Image /Width ${canvas.width} /Height ${canvas.height} ` +
        `/ColorSpace /DeviceRGB /BitsPerComponent 8 /Filter /FlateDecode /Length ${image.size} >>\nstream\n`);
    append(image);
    append("\nendstream\nendobj\n");
    const paint = `q ${width} 0 0 ${height} 0 0 cm /Figure Do Q\n`;
    object(`<< /Length ${paint.length} >>\nstream\n${paint}endstream\nendobj\n`);
    const xref = length;
    append("xref\n0 6\n0000000000 65535 f \n");
    for (const offset of offsets.slice(1)) append(String(offset).padStart(10, "0") + " 00000 n \n");
    append(`trailer\n<< /Size 6 /Root 1 0 R >>\nstartxref\n${xref}\n%%EOF\n`);
    return new Blob(parts, {type: "application/pdf"});
}

async function exportLightFigure(tiles, columns, format, white, signal) {
    if (!tiles.length) return;
    const paneWidth = columns === 1 ? 1080 : 840;
    const canvas = document.createElement("canvas");
    const ctx = canvas.getContext("2d", {alpha: false});
    const keys = tiles.map(({chart}) => lightCaption(ctx, chart, paneWidth - 16));
    const {rows, height} = lightRows(keys, columns);
    const width = paneWidth * columns;
    const scale = Math.min(3, 16000 / Math.max(width, height), Math.sqrt(48000000 / (width * height)));
    if (scale < 1) throw new Error("Too many panels for one canvas. Hide some panels before exporting.");
    canvas.width = Math.round(width * scale);
    canvas.height = Math.round(height * scale);
    ctx.scale(canvas.width / width, canvas.height / height);
    ctx.fillStyle = white ? "#fff" : getComputedStyle(tiles[0].chart.frame.node).getPropertyValue("--surface").trim();
    ctx.fillRect(0, 0, width, height);
    tiles.forEach((tile, i) => {
        ctx.save();
        const row = rows[Math.floor(i / columns)];
        ctx.translate(i % columns * paneWidth + 8, row.offset + 4);
        paintLightTile(ctx, tile, paneWidth - 16, row, keys[i], white);
        ctx.restore();
    });
    const file = format === "pdf" ? await lightFigurePdf(canvas, width * .75, height * .75) :
        await new Promise(resolve => canvas.toBlob(resolve, "image/png"));
    canvas.width = canvas.height = 1;
    if (signal.aborted) return;
    if (!file) throw new Error("The browser could not encode this figure.");
    const link = document.createElement("a");
    link.href = URL.createObjectURL(file);
    link.download = `light-curves.${format}`;
    link.click();
    setTimeout(() => URL.revokeObjectURL(link.href), 1000);
}

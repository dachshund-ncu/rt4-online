"use strict";

// Replay the Canvas 2D renderer at publication resolution. No viewport crops,
// interactive overlay, DOM screenshots, scientific requests or live camera edits.
function paintLightTile(ctx, {title, chart}, width, height, white) {
    const styles = getComputedStyle(chart.frame.node);
    const colors = white ? {surface: "#fff", foreground: "#20242a", muted: "#424952",
        outline: "#676f7a", "plot-grid": "#dfe3e8"} : Object.fromEntries(
        ["surface", "foreground", "muted", "plot-grid", "outline"].map(k => [k, styles.getPropertyValue("--" + k).trim()]));
    const frame = Object.assign(Object.create(PlotFrame.prototype), {
        width, height, colors, ink: ctx, options: {}, toolbar: {offsetLeft: 0},
        range: chart.frame.range, labels: chart.frame.labels,
        errorOpacity: white ? .5 : parseFloat(styles.getPropertyValue("--plot-error-opacity")),
    });
    const plot = Object.assign(Object.create(LinePlot.prototype), {
        frame, traces: chart.traces.filter(t => !chart.hidden.has(t.id)), hidden: new Set(),
        selectedTrace: chart.selectedTrace, showLegend: chart.showLegend,
    });
    ctx.save();
    ctx.fillStyle = colors.surface;
    ctx.fillRect(0, 0, width, height);
    ctx.font = "bold 16px system-ui, sans-serif";
    ctx.textAlign = "center";
    ctx.textBaseline = "middle";
    ctx.fillStyle = colors.foreground;
    ctx.fillText(title, width / 2, 16, width - 32);
    frame.rect = {left: 86, right: width - 24, top: plot.legendHeight(width, height * 3) + 32, bottom: height - 46};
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
    const paneHeight = Math.max(432, ...tiles.map(t => 360 + (t.chart.showLegend ? t.chart.traces.length * 20 : 0)));
    const width = paneWidth * columns, height = paneHeight * Math.ceil(tiles.length / columns);
    const scale = Math.min(3, 16000 / Math.max(width, height), Math.sqrt(48000000 / (width * height)));
    if (scale < 1) throw new Error("Too many panels for one canvas. Hide some panels before exporting.");
    const canvas = document.createElement("canvas");
    canvas.width = Math.round(width * scale);
    canvas.height = Math.round(height * scale);
    const ctx = canvas.getContext("2d", {alpha: false});
    ctx.scale(canvas.width / width, canvas.height / height);
    ctx.fillStyle = white ? "#fff" : getComputedStyle(tiles[0].chart.frame.node).getPropertyValue("--surface").trim();
    ctx.fillRect(0, 0, width, height);
    tiles.forEach((tile, i) => {
        ctx.save();
        ctx.translate(i % columns * paneWidth + 8, Math.floor(i / columns) * paneHeight + 4);
        paintLightTile(ctx, tile, paneWidth - 16, paneHeight - 8, white);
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

// Each row owns both displayed bounds. Only an unfinished plot gesture needs
// the raw press position as well as the marker at the nearest native channel.
export const maxIntervals = 64;

export function complete(row) {
    return row.bounds.every(Number.isFinite);
}

export function setBound(row, side, value) {
    row.bounds[side] = Number.isFinite(value) ? value : null;
    delete row.start;
}

export function clickBound(rows, value, axis) {
    let index = rows.findIndex(row => !complete(row));
    if (index < 0) {
        if (rows.length >= maxIntervals) return;
        index = rows.push({bounds: [null, null]}) - 1;
    }
    const row = rows[index];
    if (row.start) {
        // Two presses select exactly the native centres in the closed interval,
        // even when a press fell between channels or the clicks were reversed.
        const lower = Math.min(row.start.value, value), upper = Math.max(row.start.value, value);
        const channels = axis.filter(channel => channel >= lower && channel <= upper);
        if (!channels.length) {
            rows.splice(index, 1);
            return;
        }
        rows[index] = {bounds: [channels[0], channels.at(-1)]};
    } else {
        const nearest = axis.reduce((best, channel, i) =>
            Math.abs(channel - value) < Math.abs(axis[best] - value) ? i : best, 0);
        const side = Number.isFinite(row.bounds[0]) ? 1 : 0;
        setBound(row, side, axis[nearest]);
        if (!complete(row)) row.start = {value, channel: nearest + 1};
    }
    return index;
}

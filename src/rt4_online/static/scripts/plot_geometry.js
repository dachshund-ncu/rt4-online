"use strict";

const plotGeometry = (() => {
    function axis([low, high], start, end) {
        const span = high - low;
        const pixels = end - start;
        return {
            toPixel(value) {
                const fraction = Number.isFinite(span) ? (value - low) / span
                    : (value / 2 - low / 2) / (high / 2 - low / 2);
                return start + fraction * pixels;
            },
            fromPixel(pixel) {
                const fraction = (pixel - start) / pixels;
                return Number.isFinite(span) ? low + fraction * span : (1 - fraction) * low + fraction * high;
            },
        };
    }

    function boundary(sorted, value, after = false, descending = false) {
        let first = 0;
        let last = sorted.length;
        while (first < last) {
            const middle = Math.floor((first + last) / 2);
            const sample = sorted[middle];
            if ((descending ? sample > value : sample < value) || (after && sample === value)) first = middle + 1;
            else last = middle;
        }
        return first;
    }

    function edges(centers) {
        const count = centers.length;
        const result = new Float64Array(count + 1);
        result[0] = centers[0] - (count === 1 ? 0.5 : (centers[1] - centers[0]) / 2);
        for (let i = 1; i < count; i++) result[i] = centers[i - 1] + (centers[i] - centers[i - 1]) / 2;
        result[count] = centers[count - 1] + (count === 1 ? 0.5 : (centers[count - 1] - centers[count - 2]) / 2);
        return result;
    }

    function bin(edges, coordinate) {
        if (!(coordinate >= edges[0] && coordinate <= edges.at(-1))) return -1;
        return Math.min(edges.length - 2, boundary(edges, coordinate, true) - 1);
    }

    // Desktop VelocityGrid.nearest, with midpoints evaluated from the lower
    // physical center even when native channel numbers run the other way.
    function nativeChannel(axis, velocity) {
        const n = axis.length;
        if (!n || !Number.isFinite(velocity)) return -1;
        if (n === 1) return Math.abs(velocity - axis[0]) <= 0.5 ? 0 : -1;
        const reversed = axis[0] > axis[n - 1];
        const channel = row => reversed ? n - 1 - row : row;
        const at = row => axis[channel(row)];
        const low = at(0) - (at(1) - at(0)) / 2;
        const high = at(n - 1) + (at(n - 1) - at(n - 2)) / 2;
        if (!(velocity >= low && velocity <= high)) return -1;
        let left = 0, right = n;
        while (left + 1 < right) {
            const middle = Math.floor((left + right) / 2);
            const edge = at(middle - 1) + (at(middle) - at(middle - 1)) / 2;
            if (velocity < edge) right = middle;
            else left = middle;
        }
        return channel(left);
    }

    function temporalCoverage(mjd, maximumGap) {
        const centers = [];
        const representatives = [];
        for (const [index, time] of mjd.entries()) {
            if (centers.at(-1) === time) continue;
            centers.push(time);
            representatives.push(index);
        }
        const outer = edges(centers);
        const lower = outer.slice(0, -1);
        const upper = outer.slice(1);
        for (let i = 0; i + 1 < centers.length; i++) {
            if (centers[i + 1] - centers[i] > maximumGap) {
                upper[i] = Math.min(upper[i], centers[i] + maximumGap / 2);
                lower[i + 1] = Math.max(lower[i + 1], centers[i + 1] - maximumGap / 2);
            }
        }
        return {
            edges: outer, centers, representatives, lower, upper,
            at(time) {
                const index = bin(outer, time);
                if (index < 0) return -1;
                if (time >= lower[index] && time <= upper[index]) return representatives[index];
                if (index && time >= lower[index - 1] && time <= upper[index - 1]) return representatives[index - 1];
                return -1;
            },
        };
    }

    function visibleBins(edges, [low, high]) {
        if (high <= edges[0] || low >= edges.at(-1)) return null;
        return [Math.max(0, boundary(edges, low, true) - 1), Math.min(edges.length - 2, boundary(edges, high) - 1)];
    }

    function fitRange([low, high], [min, max] = [-Infinity, Infinity]) {
        const span = high - low;
        if (span >= max - min && Number.isFinite(min) && Number.isFinite(max)) return [min, max];
        if (low < min) return [min, min + span];
        if (high > max) return [max - span, max];
        return [low, high];
    }

    function expand([low, high], fraction = 0.05) {
        if (low === high) {
            const pad = Math.abs(low) * fraction || 0.5;
            return [Math.max(-Number.MAX_VALUE, low - pad), Math.min(Number.MAX_VALUE, high + pad)];
        }
        const pad = (high - low) * fraction;
        return Number.isFinite(pad) ? [Math.max(-Number.MAX_VALUE, low - pad), Math.min(Number.MAX_VALUE, high + pad)]
            : [low, high];
    }

    function ticks([low, high], count, minimumStep = 0) {
        if (high < low) return {values: [], step: minimumStep || 1};
        const spacing = Math.max(minimumStep, (high - low) / Math.max(1, count));
        if (!Number.isFinite(spacing) || !(spacing > 0)) return {values: [low, high], step: high - low};
        const decade = 10 ** Math.floor(Math.log10(spacing));
        const rounded = decade * [1, 2, 2.5, 5, 10].find(ratio => decade * ratio >= spacing);
        const step = minimumStep === 1 ? Math.ceil(rounded) : rounded;
        if (!Number.isFinite(step) || !(step > 0)) return {values: [low, high], step: spacing};
        const values = [];
        const first = Math.ceil(low / step);
        for (let i = 0; i <= count + 1; i++) {
            const value = (first + i) * step;
            if (value > high || (i > 0 && value <= values.at(-1))) break;
            if (value >= low) values.push(value);
        }
        return {values, step};
    }

    function yearTicks([low, high], count) {
        const unixEpochMjd = 40587;
        const dayMs = 86400000;
        const firstDay = Math.ceil(low);
        const lastDay = Math.floor(high);
        if (firstDay > lastDay) return [];
        const year = mjd => new Date((mjd - unixEpochMjd) * dayMs).getUTCFullYear();
        const firstYear = year(firstDay);
        const lastYear = year(lastDay);
        if (!Number.isFinite(firstYear) || !Number.isFinite(lastYear)) return [];
        const {values} = ticks([firstYear, lastYear], count, 1);
        const jan1 = new Date(0);
        return values.map(year => ({
            label: String(year), value: jan1.setUTCFullYear(year, 0, 1) / dayMs + unixEpochMjd,
        })).filter(({value}) => value >= firstDay && value <= lastDay);
    }

    function label(value, step, decimals = 0) {
        if (step === 1 && decimals === 0 && Number.isInteger(value)) return String(value);
        const magnitude = Math.abs(value);
        if (magnitude > 0 && (magnitude < 0.0001 || magnitude >= 1e7)) {
            const precision = Math.min(15, Math.max(3, Math.ceil(Math.log10(magnitude / step)) + 1));
            return Number(value.toPrecision(Number.isFinite(precision) ? precision : 6)).toExponential();
        }
        const digits = Math.min(15, Math.max(decimals, 0, Math.ceil(-Math.log10(step)) + 1));
        return Number.isFinite(digits) ? value.toFixed(digits) : String(value);
    }

    return {axis, boundary, edges, bin, nativeChannel, temporalCoverage, visibleBins, fitRange, expand, ticks, yearTicks, label};
})();

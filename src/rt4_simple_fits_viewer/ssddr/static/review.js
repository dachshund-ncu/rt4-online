import {SpectrumPlot} from './review_plot.js';

const $ = id => document.getElementById(id);
const form = $('archive-form');
const headers = {'X-CSRF-Token': form.dataset.csrf};
const stages = [...document.querySelectorAll('[data-stage]')];
const tools = [...document.querySelectorAll('[data-tool]')];
const status = $('status');
const themes = ['dark', 'light'];
const preferred = localStorage.getItem('ssddr-appearance');
document.documentElement.dataset.theme = themes.includes(preferred) ? preferred : 'dark';
let state = JSON.parse($('initial').textContent);
let pol = 'LHC';
let mode = 'scan';
let pair;
let workspaceVisible = true;
let selectedArchive = false;
let pendingCalibration = false;
let tool = 'fit';
let pending = [];
let requestNumber = 0;
let busy = false;
let lastPlots;
let exported = false;
let renderedPair, renderedPol, renderedRevision, renderedObservation;
let previewJob;
let displayedScan, displayedStack, displayedPair, diagnosticsKey;
const scanCache = new Map();
const stackCache = new Map();
const pairLocations = {};
const overview = new SpectrumPlot($('overview'), addRange);
const plot = new SpectrumPlot($('primary'), addRange);
const finalPlot = new SpectrumPlot($('final-plot'), addRange);
const stackPlot = new SpectrumPlot($('stack-plot'));
const tsysPlot = new SpectrumPlot($('temperature'), null, locatePair);
const amplitudePlot = new SpectrumPlot($('amplitude'), null, locatePair);
const epochPlot = new SpectrumPlot($('epoch-plot'));
const combinedPlot = new SpectrumPlot($('combined-plot'));
const membersPlot = new SpectrumPlot($('members-plot'));
overview.linkX(plot);
tsysPlot.linkX(amplitudePlot);
const plots = [overview, plot, finalPlot, stackPlot, tsysPlot, amplitudePlot, epochPlot, combinedPlot, membersPlot];

function message(text, kind = '') {
    status.textContent = text;
    status.dataset.kind = kind;
}

function hideDownload() {
    exported = false;
    $('download').hidden = true;
    $('download').removeAttribute('href');
    $('exported-name').value = '';
}

async function json(url, options, valid = () => true) {
    for (let attempt = 0; attempt < 30 && valid(); attempt++) {
        const response = await fetch(url, options);
        const body = await response.json().catch(() => ({}));
        if (response.ok) return body;
        if (body.kind === 'busy' && attempt < 29) {
            await new Promise(resolve => setTimeout(resolve, 120));
            continue;
        }
        throw Object.assign(new Error(body.error || 'The workspace request failed.'), {result: body});
    }
    return null;
}

function call(operation, data, valid) {
    return json(`/review/${state.id}/${operation}`, {
        method: 'POST', headers: {...headers, 'Content-Type': 'application/json'},
        body: JSON.stringify({revision: state.revision, ...data}),
    }, valid);
}

function row() { return state.polarizations[pol]; }
function otherPol() { return pol === 'RHC' ? 'LHC' : 'RHC'; }
function selected() { return state.pairs.find(item => item.id === pair); }
function decision() { return row().decisions[pair] || {status: 'undecided', edits: [], fit: null}; }
function observingLabel(mode) { return mode === 'on-off' ? 'On-off' : 'Frequency-switch'; }
function fitStatus() { return decision().fit || row().scan_fit; }
function asNumber(value, places = 3) { return Number.isFinite(value) ? value.toFixed(places) : '—'; }
function calibrationLabel(settings) {
    const method = settings.table || 'MANUAL';
    return settings.factor === null ? 'Antenna temperature · K' : `${settings.factor} Jy/K · ${method}`;
}

function paintArchive() {
    const body = $('archive-rows');
    const names = [selectedArchive && $('archive').files[0]?.name, state?.filename].filter(Boolean);
    body.replaceChildren(...names.map((name, index) => {
        const pending = selectedArchive && index === 0;
        const cells = [name, pending ? 'Not started' : exported ? 'Completed' : 'In progress',
            observingLabel(pending ? $('observing-mode').value : state.observing_mode), pending ? '' : state.source,
            pending ? '' : exported ? 'Final spectra' : state.stage === 'Export' ? 'Final spectra' :
                `${state.stage} · ${state.polarizations[state.stage].summary ? 'Final-spectrum editing' : 'Scan selection'}`,
            (pending ? pendingCalibration : state.automatic_calibration) ? 'On' : 'Off'];
        const line = document.createElement('tr');
        line.tabIndex = 0;
        for (const cell of cells) {
            const element = document.createElement('td');
            element.textContent = cell;
            line.append(element);
        }
        line.addEventListener('dblclick', () => pending ? form.requestSubmit() : resume());
        body.dataset.selected = pending ? 'archive' : 'active';
        return line;
    }));
    $('workspace-counts').textContent = `Not started ${selectedArchive ? 1 : 0}   ·   In progress ${state && !exported ? 1 : 0}   ·   Completed ${exported ? 1 : 0}`;
    $('archive-name').textContent = names[0] || '';
    $('open-archive').querySelector('span:last-child').textContent = !selectedArchive && state ? 'Resume reduction' : 'Start reduction';
    $('open-archive').disabled = busy || (!selectedArchive && !state);
    $('remove-archive').disabled = busy || !selectedArchive;
    $('archive').disabled = $('observing-mode').disabled = busy;
    $('disable-tables').checked = !(selectedArchive || !state ? pendingCalibration : state.automatic_calibration);
    $('disable-tables').disabled = busy;
}

function desktopValues() {
    $('scan-mode').textContent = tool === 'fit' ? 'Polynomial fit' : tool === 'edit' ? 'Channel removal' : 'Zoom';
    $('scan-count').textContent = `${selected().number} / ${state.pairs.length}`;
    $('fit-order').textContent = fitStatus()?.degree ?? '—';
    $('rms').textContent = asNumber(lastPlots?.statistics?.rms);
    $('snr').textContent = asNumber(lastPlots?.statistics?.snr);
    const temperatures = state.diagnostics?.tsys || [];
    const start = (selected().number - 1) * 2;
    $('bbc-temperatures').replaceChildren(...state.bbcs.flatMap(bbc => {
        const key = document.createElement('dt'), value = document.createElement('dd');
        const a = temperatures[start]?.[bbc.slot - 1], b = temperatures[start + 1]?.[bbc.slot - 1];
        key.textContent = `BBC ${bbc.slot}`;
        value.textContent = `${asNumber(a !== null && b !== null ? (a + b) / 2 : NaN, 2)} K`;
        if (bbc.slot === row().bbc) { key.className = 'active'; value.className = 'active'; }
        return [key, value];
    }));
}

function paintControls() {
    $('welcome').hidden = !workspaceVisible;
    $('workspace').hidden = workspaceVisible || !state;
    $('open-archive').disabled = busy || (!selectedArchive && !state);
    $('menu-workspace').disabled = workspaceVisible || !state;
    $('menu-properties').disabled = !state;
    $('menu-tables').disabled = busy || !state;
    $('menu-scans').disabled = busy || workspaceVisible || mode !== 'scan';
    $('menu-fit-settings').disabled = workspaceVisible || mode === 'combined';
    $('menu-members').disabled = busy || workspaceVisible || mode !== 'scan' || !row().bbc;
    $('menu-export').disabled = !state || Boolean(state.export_block);
    $('download').setAttribute('aria-disabled', String(busy));
    $('bbc-controls').hidden = $('bbc-other-controls').hidden = workspaceVisible || mode !== 'scan';
    if (workspaceVisible) paintArchive();
    if (!state || workspaceVisible) return;
    const combined = mode === 'combined', scan = mode === 'scan', settings = row();
    $('observation').textContent = `${state.source} · ${state.filename} · ${combined ? `${exported ? 'Completed · ' : ''}Final spectra` : `${pol} · ${scan ? 'Scan selection' : 'Final-spectrum editing'}`}`;
    $('work-title').textContent = combined ? 'Final spectra' : scan ? `${pol} · Pair ${selected().number}` : `${pol} · Stack summary`;
    $('view-tabs').hidden = mode !== 'final';
    $('properties').hidden = !combined;
    $('end-reduction').hidden = !combined;
    for (const button of stages) {
        const stage = button.dataset.stage;
        if (stage === 'Export') {
            button.hidden = combined || Boolean(state.export_block);
        } else {
            button.hidden = !combined && (stage === pol || !state.rhc_unlocked);
            button.querySelector('span:last-child').textContent = combined ? `Edit ${stage}` : `Return to ${stage}`;
        }
        button.disabled = busy || (stage === 'RHC' && !state.rhc_unlocked);
    }
    $('polarization-work').hidden = combined;
    $('export-view').hidden = !combined;
    $('polarization-work').dataset.view = mode;
    if (combined) {
        $('export-block').textContent = state.export_block || state.grid_warning || '';
        $('allow-grid').hidden = !state.grid_warning || state.index_pairing || !Object.values(state.polarizations).every(item => item.confirmed);
        $('export').disabled = busy || Boolean(state.export_block);
        $('export-calibration').textContent = ['LHC', 'RHC'].map(name => {
            const current = state.polarizations[name];
            return current.confirmed ? `${name} · BBC ${current.bbc} · ${calibrationLabel(current)}` : '';
        }).filter(Boolean).join('     /     ');
        return;
    }
    const bbc = state.bbcs.find(item => item.slot === settings.bbc);
    $('polarization-label').textContent = `${pol} · BBC ${settings.bbc ?? '—'}`;
    $('default-note').textContent = settings.bbc ? '' : state.default_note || 'Select the BBC in Advanced.';
    $('default-note').hidden = Boolean(settings.bbc);
    for (const [id, name] of [['bbc', pol], ['bbc-other', otherPol()]]) {
        $(`${id}-polarization`).textContent = name;
        if (renderedObservation !== state.id) {
            $(id).replaceChildren(new Option('Select BBC …', ''), ...state.bbcs.map(item =>
                new Option(`BBC ${item.slot} · ${item.rest_mhz} MHz`, item.slot)));
        }
        $(id).value = state.polarizations[name].bbc ?? '';
        $(id).disabled = busy;
    }
    if (scan && (renderedObservation !== state.id || renderedRevision !== state.revision || renderedPol !== pol)) {
        $('pair-list').replaceChildren(...state.pairs.map(item => {
            const button = document.createElement('button');
            button.type = 'button'; button.dataset.pair = item.id;
            button.setAttribute('aria-current', String(item.id === pair));
            const badge = document.createElement('small');
            badge.textContent = settings.decisions[item.id]?.status || 'undecided';
            button.append(`Scan ${item.number}`, badge);
            return button;
        }));
        renderedPair = pair; renderedRevision = state.revision; renderedPol = pol;
    } else if (scan && renderedPair !== pair) {
        $('pair-list').querySelector('[aria-current="true"]')?.setAttribute('aria-current', 'false');
        $('pair-list').querySelector(`[data-pair="${CSS.escape(pair)}"]`)?.setAttribute('aria-current', 'true');
        renderedPair = pair;
    }
    renderedObservation = state.id;
    $('pairs-tab').disabled = busy;
    $('summary-tab').querySelector('span:last-child').textContent = `Finish ${pol}`;
    $('summary-tab').disabled = busy || !settings.order.length;
    $('decision-panel').hidden = !scan;
    $('summary-panel').hidden = scan;
    $('calibration-panel').hidden = scan;
    $('scan-plots').hidden = !scan;
    $('summary-plots').hidden = scan;
    $('restore-scan').hidden = !scan;
    $('restore-final').hidden = scan;
    $('decision-status').textContent = fitStatus() ? `Current decision · ${decision().status}` : 'Fit a continuum baseline to enable acceptance.';
    $('accept').disabled = busy || !fitStatus() || !bbc;
    $('reject').disabled = busy || decision().status !== 'accepted';
    $('discard').disabled = busy || !bbc;
    $('previous-pair').disabled = $('next-pair').disabled = busy;
    $('restore-scan').disabled = busy || !decision().edits.length;
    $('restore-final').disabled = busy || !settings.final.length;
    $('kelvin').disabled = busy || settings.factor === null;
    const tableAvailable = bbc && Object.values(state.available_tables).some(([low, high]) =>
        bbc.rest_mhz / 1000 > low && bbc.rest_mhz / 1000 < high);
    $('use-tables').disabled = busy || !tableAvailable;
    $('use-tables').title = tableAvailable ? '' : 'Import calibration tables covering this BBC in Advanced.';
    $('manual-factor').disabled = busy;
    $('factor').disabled = busy;
    $('calibration-form').querySelector('button[type="submit"]').disabled = busy;
    $('calibration-status').textContent = calibrationLabel(settings);
    $('confirm').disabled = busy || settings.confirmed;
    $('confirm').querySelector('span:last-child').textContent = pol === 'RHC' ? 'Finish reduction' : 'Finish polarization';
    $('stack-order').textContent = settings.order.map(id => state.pairs.find(item => item.id === id).number).join(' → ') || 'No accepted pairs';
    document.querySelector('[data-tool="fit"] span:last-child').textContent = scan ? 'Fit polynomial mode' : 'Fit Polynomial';
    document.querySelector('[data-tool="pan"]').hidden = scan;
    $('reset-view').hidden = scan;
    for (const button of tools) button.disabled = busy || !bbc;
    desktopValues();
}

function clearPlots() {
    lastPlots = null;
    displayedScan = displayedStack = displayedPair = diagnosticsKey = undefined;
    for (const item of plots) item.fill(null);
}

function markers() {
    if (!state || mode === 'combined') return [];
    const marks = [];
    if (mode === 'scan') {
        for (const step of decision().edits) for (const bounds of step) marks.push({tool: 'edit', bounds});
    } else {
        for (const step of row().final) if (step.kind === 'edit') {
            for (const bounds of step.bounds) marks.push({tool: 'edit', bounds});
        }
    }
    for (const bounds of pending) if (bounds.every(Number.isFinite)) marks.push({tool, bounds});
    return marks;
}

function showDiagnostics(key) {
    const data = state.diagnostics;
    if (!data) return;
    const slot = row().bbc - 1;
    const index = selected().number - 1;
    const temperature = data.tsys.map(item => item[slot]);
    const styles = state.pairs.map(item => row().decisions[item.id]?.status);
    const signature = JSON.stringify([key, pair, slot, styles]);
    if (signature === diagnosticsKey) return;
    diagnosticsKey = signature;
    const cursor = data.pair_hours[index];
    const timeMargin = (data.scan_hours.at(-1) - data.scan_hours[0]) * 0.03;
    const domain = [data.scan_hours[0] - timeMargin, data.scan_hours.at(-1) + timeMargin];
    const active = {name: 'Current scan', points: true, color: '--cursor-color', size: 3.5};
    tsysPlot.fill({x: data.scan_hours, axis: '', unit: 'Tsys (K)', cursor, domain, traces: [
        ...state.bbcs.filter(bbc => bbc.slot !== row().bbc).map(bbc => ({
            name: `BBC ${bbc.slot}`, samples: data.tsys.map(item => item[bbc.slot - 1]), points: true, size: 2,
        })),
        {name: `BBC ${row().bbc}`, samples: temperature, points: true, color: '--accepted', size: 2},
        {...active, x: data.scan_hours.slice(index * 2, index * 2 + 2), samples: temperature.slice(index * 2, index * 2 + 2)},
    ]}, `${key}/tsys`);
    amplitudePlot.fill({x: data.pair_hours, axis: 'Hours since start', unit: 'Original scan amplitude sum', cursor, domain, traces: [
        {name: 'Amplitude', samples: data.amplitude[slot], points: true, colors: styles.map(value =>
            value === 'accepted' ? '--accepted' : value === 'rejected' ? '--rejected' : '--blue')},
        {...active, x: [cursor], samples: [data.amplitude[slot][index]]},
    ]}, `${key}/amplitude`);
}

function showPlots(data) {
    lastPlots = data;
    if (mode === 'combined') {
        combinedPlot.fill(data.combined || data.LHC || data.RHC, `${state.id}/export`);
    } else {
        const display = {...data.calibrated, unit: row().factor === null ? 'Antenna temperature (K)' :
            'Flux density (Jy), F = ' + row().factor + ' × Tₐ'};
        finalPlot.fill(display, `${state.id}/${pol}/final`);
        epochPlot.fill(data.epoch, `${state.id}/${pol}/mjd`);
    }
    syncTools();
}

function scanInputs() {
    const prefix = `${state.id}/${pol}`;
    const id = `${prefix}/${pair}`;
    const signature = JSON.stringify([row().bbc, fitStatus(), decision().edits]);
    const order = row().order.map(id => {
        const {fit, edits} = row().decisions[id];
        return [id, fit, edits];
    });
    const stack = JSON.stringify([row().bbc, order]);
    return {prefix, id, signature, stack};
}

function cacheScan(inputs, data) {
    if (data.unfolded && scanCache.get(inputs.id)?.signature !== inputs.signature) {
        const {unfolded, comparison, statistics} = data;
        const scan = unfolded.traces.find(trace => trace.name === 'Scan');
        const continuum = unfolded.traces.find(trace => trace.name === 'Fit samples');
        const baseline = unfolded.traces.find(trace => trace.name === 'Baseline');
        const remaining = {...scan, name: 'Outside fit', color: '--residual-color',
            samples: continuum ? scan.samples.map((value, i) => continuum.samples[i] === null ? value : null) : scan.samples};
        const traces = continuum ? [continuum, remaining] : [remaining];
        scanCache.set(inputs.id, {signature: inputs.signature, comparison, rms: statistics.rms, baseline,
            overview: {...unfolded, axis: '', traces},
            detail: {...unfolded, traces: baseline ? [...traces, baseline] : traces}});
    }
    if (data.statistics && 'snr' in data.statistics && stackCache.get(inputs.prefix)?.signature !== inputs.stack) {
        stackCache.set(inputs.prefix, {signature: inputs.stack, mean: data.stack?.traces[0].samples, snr: data.statistics.snr});
    }
}

function renderScan(inputs, scan, stack) {
    if (displayedPair !== inputs.id || displayedScan !== scan) {
        overview.fill(scan?.overview, `${inputs.id}/overview`);
        plot.autoY = scan?.baseline?.samples;
        plot.fill(scan?.detail, inputs.id);
    }
    if (displayedPair !== inputs.id || displayedScan !== scan || displayedStack !== stack) {
        const comparison = scan?.comparison;
        const mean = stack?.mean;
        const traces = [...(comparison?.traces || []), ...(mean ? [{name: 'Stack mean', samples: mean}] : [])];
        const x = comparison?.x || mean?.map((_, i) => i);
        stackPlot.fill(x && {x, axis: 'Stack channel (zero-based)', unit: 'K', traces}, `${inputs.prefix}/stack`);
    }
    displayedPair = inputs.id;
    displayedScan = scan;
    displayedStack = stack;
    lastPlots = {statistics: {rms: scan?.rms, snr: stack?.snr}};
    if (row().bbc) showDiagnostics(inputs.prefix);
    else { tsysPlot.fill(null); amplitudePlot.fill(null); diagnosticsKey = undefined; }
    desktopValues();
}

function failed(error) {
    const replacement = error.result?.state;
    if (replacement && replacement.id === state?.id) {
        state = replacement;
        hideDownload();
        if (mode === 'final' && !row().summary) mode = 'scan';
        paintControls();
        clearPlots();
        preview();
    } else if (error.result?.kind === 'gone') {
        state = null;
        workspaceVisible = true;
        hideDownload();
        paintControls();
        clearPlots();
    }
    message(error.message, 'error');
}

function preview() {
    const number = ++requestNumber;
    const valid = () => number === requestNumber;
    if (!state || workspaceVisible) return;
    const data = {view: mode, pol, pair};
    const inputs = mode === 'scan' && scanInputs();
    if (inputs) {
        const scan = scanCache.get(inputs.id);
        const stack = stackCache.get(inputs.prefix);
        const currentScan = scan?.signature === inputs.signature ? scan : undefined;
        const currentStack = stack?.signature === inputs.stack ? stack : undefined;
        renderScan(inputs, currentScan, currentStack);
        const parts = [];
        if (!currentScan && row().bbc) parts.push('scan');
        if (!currentStack && row().order.length) parts.push('stack');
        $('scan-plots').setAttribute('aria-busy', String(Boolean(parts.length)));
        if (!parts.length) {
            if (status.dataset.kind === 'preview') message('');
            return;
        }
        data.parts = parts;
        message(parts.includes('scan') ? 'Loading scan…' : 'Updating stack…', 'preview');
    } else if (mode !== 'combined' && !row().bbc) return;
    // Let one preview finish, then request only the latest selection still missing data.
    if (previewJob) return;
    const id = state.id, revision = state.revision;
    previewJob = (async () => {
        let received = false;
        try {
            const result = await call('preview', data, valid);
            if (!result) return;
            if (inputs && state?.id === id && state.revision === revision) {
                cacheScan(inputs, result.plots);
                received = true;
            } else if (valid()) showPlots(result.plots);
        } catch (error) {
            if (valid()) {
                $('scan-plots').setAttribute('aria-busy', 'false');
                failed(error);
            }
        } finally {
            previewJob = null;
            if (!busy && (received || !valid())) preview();
        }
    })();
}

function syncTools() {
    const marks = markers();
    for (const graph of [overview, plot, finalPlot]) graph.setTool(tool, marks);
}

function changeTool(value, open = false) {
    tool = value;
    pending = [];
    if (tool === 'fit' && state && mode !== 'combined') {
        const saved = mode === 'scan' ? fitStatus() : row().final.find(step => step.kind === 'fit');
        $('degree').value = saved?.degree ?? 10;
        $('edge').value = (saved?.edge ?? 0.01) * 100;
    }
    for (const button of tools) button.setAttribute('aria-pressed', String(button.dataset.tool === tool));
    $('interval-editor').hidden = !open || tool === 'pan';
    $('edit-bounds').hidden = tool === 'pan';
    $('fit-options').hidden = tool !== 'fit';
    $('apply-tool').querySelector('span:last-child').textContent = tool === 'edit' ? 'Perform Removal' : mode === 'scan' ? 'Perform Polyfit' : 'Perform Fit';
    $('tool-title').textContent = tool === 'fit' ? 'Continuum intervals' : 'Channel removal intervals';
    $('tool-hint').textContent = mode === 'scan' ? 'Select two channel bounds on the plot.' : 'Select two velocity bounds (km/s) on the plot.';
    renderIntervals();
    if (state && mode === 'scan' && !workspaceVisible) desktopValues();
}

function renderIntervals() {
    $('intervals').replaceChildren(...pending.map((bounds, index) => {
        const group = document.createElement('div'); group.className = 'interval-row';
        bounds.forEach((value, side) => {
            const label = document.createElement('label'); label.textContent = side ? 'Last' : 'First';
            const input = document.createElement('input'); input.type = 'number';
            input.step = mode === 'scan' ? '1' : 'any'; input.value = Number.isFinite(value) ? String(value) : '';
            input.addEventListener('input', () => {
                pending[index][side] = input.value === '' ? NaN : Number(input.value);
                syncTools();
                updateApply();
            });
            label.append(input); group.append(label);
        });
        const remove = document.createElement('button'); remove.type = 'button'; remove.textContent = '×';
        remove.setAttribute('aria-label', `Remove interval ${index + 1}`);
        remove.addEventListener('click', () => { pending.splice(index, 1); renderIntervals(); });
        group.append(remove);
        return group;
    }));
    updateApply();
    syncTools();
}

function updateApply() {
    $('apply-tool').disabled = busy || tool === 'pan' || !pending.every(interval => interval.every(Number.isFinite)) ||
        (!pending.length && !(state && mode !== 'combined' && tool === 'fit' &&
            (mode === 'scan' ? fitStatus() : row().final.find(step => step.kind === 'fit'))));
}

function addRange(a, b) {
    if (busy || pending.length >= 64) return;
    if (mode === 'scan') {
        a = Math.max(1, Math.ceil(a));
        b = Math.min(state.channels, Math.floor(b));
        if (a > b) return;
    }
    pending.push([a, b]);
    renderIntervals();
}

function navigate(stage, view = 'scan') {
    if (!state || busy) return;
    workspaceVisible = false;
    const previous = mode;
    mode = stage === 'Export' ? 'combined' : view;
    if (stage !== 'Export') {
        pol = stage;
        pair = pairLocations[pol] || state.pairs[0].id;
    }
    if (mode === 'combined' && !state.export_block && exported) message('');
    if (previous !== mode || mode !== 'scan') clearPlots();
    changeTool(mode === 'combined' ? 'pan' : 'fit');
    paintControls();
    preview();
}

function resume() {
    if (!state || busy) return;
    if (state.stage === 'Export') navigate('Export');
    else navigate(state.stage, state.polarizations[state.stage].summary ? 'final' : 'scan');
}

function advancePair(step) {
    const length = state.pairs.length;
    selectPair(state.pairs[(selected().number - 1 + step + length) % length].id);
}

function selectPair(id) {
    if (!id || busy) return;
    $('pair-list').closest('details').open = false;
    if (id === pair) return;
    pair = pairLocations[pol] = id;
    changeTool(tool);
    paintControls();
    preview();
}

function locatePair(hour) {
    const hours = state.diagnostics.pair_hours;
    let nearest = 0;
    for (let i = 1; i < hours.length; i++) {
        if (Math.abs(hours[i] - hour) < Math.abs(hours[nearest] - hour)) nearest = i;
    }
    selectPair(state.pairs[nearest].id);
}

async function command(action, fields = {}, advance = false) {
    if (busy) return;
    const accepted = mode === 'scan' && decision().status === 'accepted';
    const parts = action === 'accept' || (action === 'reject' && accepted) ? ['stack'] :
        ['fit_scan', 'edit_scan', 'reset_scan'].includes(action) ? ['scan'] : null;
    if (mode === 'scan') {
        const changesScan = parts?.includes('scan');
        const changesStack = action === 'accept' ? !accepted : (action === 'reject' || changesScan) && accepted;
        if (changesScan || changesStack) {
            renderScan(scanInputs(), changesScan ? undefined : displayedScan, changesStack ? undefined : displayedStack);
        }
    }
    busy = true;
    ++requestNumber;
    paintControls();
    updateApply();
    message('Updating observation…');
    let result;
    try {
        await previewJob;
        result = await call('command', {pol, pair, ...fields, action, ...(parts && {parts})});
        if (!result) return;
        state = result.state;
        if (parts) cacheScan(scanInputs(), result.plots);
        if (!state.export_current) hideDownload();
        message('');
    } catch (error) {
        failed(error);
    } finally {
        busy = false;
    }
    if (!result) { paintControls(); updateApply(); preview(); return; }
    if (action === 'confirm') { navigate(state.stage, 'scan'); return; }
    if (action === 'bbc' && fields.pol !== otherPol()) {
        pair = pairLocations[pol] = state.pairs[0].id;
    }
    if (action === 'summary') { mode = 'final'; clearPlots(); }
    if (action === 'calibrate') $('calibration-dialog').close();
    if (advance && state.pairs.length > 1) { advancePair(1); return; }
    changeTool(tool);
    paintControls();
    if (result.plots && mode !== 'scan') showPlots(result.plots);
    else preview();
}

function backToWorkspace() {
    if (busy) return;
    ++requestNumber;
    workspaceVisible = true;
    if (status.dataset.kind === 'preview') message('');
    paintControls();
}

form.addEventListener('submit', async event => {
    event.preventDefault();
    if (busy) return;
    if (!selectedArchive) { resume(); return; }
    const data = new FormData(form);
    data.set('table_calibration', pendingCalibration ? 'on' : 'off');
    busy = true; ++requestNumber; paintControls(); message('Opening observation…');
    let prepared = false;
    try {
        const reply = await json(form.action, {method: 'POST', headers, body: data});
        state = reply.state;
        selectedArchive = false;
        form.reset();
        pairLocations.LHC = pairLocations.RHC = null;
        renderedRevision = null;
        scanCache.clear();
        stackCache.clear();
        clearPlots();
        for (const item of plots) item.clearSession();
        hideDownload(); message(''); prepared = true;
    } catch (error) { failed(error); }
    finally { busy = false; }
    if (prepared) resume(); else paintControls();
});

$('archive').addEventListener('change', () => {
    selectedArchive = Boolean($('archive').files.length);
    if (selectedArchive) message('');
    paintArchive();
});
$('observing-mode').addEventListener('change', paintArchive);
$('remove-archive').addEventListener('click', () => { form.reset(); selectedArchive = false; paintArchive(); });
$('menu-open').addEventListener('click', () => { backToWorkspace(); $('archive').click(); });
for (const id of ['menu-workspace', 'back-workspace', 'end-reduction']) $(id).addEventListener('click', backToWorkspace);
for (const button of stages) button.addEventListener('click', () => navigate(button.dataset.stage));
for (const button of tools) button.addEventListener('click', () => changeTool(button.dataset.tool));
$('pairs-tab').addEventListener('click', () => navigate(pol));
$('summary-tab').addEventListener('click', () => row().summary ? navigate(pol, 'final') : command('summary'));
$('pair-list').addEventListener('click', event => selectPair(event.target.closest('[data-pair]')?.dataset.pair));
$('previous-pair').addEventListener('click', () => advancePair(-1));
$('next-pair').addEventListener('click', () => advancePair(1));
$('bbc').addEventListener('change', () => { if ($('bbc').value) command('bbc', {slot: Number($('bbc').value)}); else paintControls(); });
$('bbc-other').addEventListener('change', () => {
    if ($('bbc-other').value) command('bbc', {slot: Number($('bbc-other').value), pol: otherPol()});
    else paintControls();
});
$('reset-view').addEventListener('click', () => { for (const item of plots) item.reset(); });
$('edit-bounds').addEventListener('click', () => { $('interval-editor').hidden = !$('interval-editor').hidden; });
$('menu-fit-settings').addEventListener('click', () => changeTool('fit', true));
$('close-intervals').addEventListener('click', () => { $('interval-editor').hidden = true; });
$('add-interval').addEventListener('click', () => { if (pending.length < 64) { pending.push([null, null]); renderIntervals(); } });
$('apply-tool').addEventListener('click', () => {
    const fit = mode === 'scan' ? fitStatus() : row().final.find(step => step.kind === 'fit');
    const fields = {bounds: pending.length ? pending : fit?.bounds};
    if (tool === 'fit') Object.assign(fields, {degree: $('degree').valueAsNumber, edge: $('edge').valueAsNumber / 100});
    command(`${tool}_${mode === 'scan' ? 'scan' : 'final'}`, fields);
});
for (const [id, action] of [['reject', 'reject'], ['restore-scan', 'reset_scan'], ['restore-final', 'reset_final'], ['confirm', 'confirm'], ['allow-grid', 'index_pairing']]) {
    $(id).addEventListener('click', () => command(action));
}
$('accept').addEventListener('click', () => command('accept', {}, true));
$('discard').addEventListener('click', () => command('reject', {}, true));
$('manual-factor').addEventListener('click', () => {
    $('factor').value = row().factor ?? '';
    $('calibration-dialog').showModal();
});
$('calibration-form').addEventListener('submit', event => {
    event.preventDefault();
    command('calibrate', {factor: $('factor').valueAsNumber});
});
$('kelvin').addEventListener('click', () => command('calibrate', {factor: null}));
$('use-tables').addEventListener('click', () => command('table_calibration'));
$('disable-tables').addEventListener('change', event => {
    const enabled = !event.target.checked;
    if (state && !selectedArchive) command('automatic_calibration', {enabled});
    else { pendingCalibration = enabled; paintArchive(); }
});
$('menu-tables').addEventListener('click', () => {
    $('tables-error').textContent = '';
    $('tables-dialog').showModal();
});
$('tables-form').addEventListener('submit', async event => {
    event.preventDefault();
    if (busy) return;
    const data = new FormData(event.currentTarget);
    data.set('revision', state.revision);
    const submit = event.submitter;
    busy = true;
    ++requestNumber;
    submit.disabled = true;
    try {
        const reply = await json(`/review/${state.id}/calibration`, {method: 'POST', headers, body: data});
        state = reply.state;
        $('tables-dialog').close();
        $('tables-form').reset();
        message('Calibration tables loaded.');
    } catch (error) {
        if (error.result?.state || error.result?.kind === 'gone') failed(error);
        else $('tables-error').textContent = error.message;
    } finally {
        busy = false;
        submit.disabled = false;
        paintControls();
        preview();
    }
});
for (const button of document.querySelectorAll('[data-close]')) button.addEventListener('click', () => $(button.dataset.close).close());
$('menu-help').addEventListener('click', () => $('help-dialog').showModal());
$('menu-scans').addEventListener('click', async () => {
    if (busy) return;
    busy = true;
    paintControls();
    message('Writing scan JSON…');
    let download;
    try {
        const response = await fetch(`/review/${state.id}/scans`, {
            method: 'POST', headers: {...headers, 'Content-Type': 'application/json'},
            body: JSON.stringify({revision: state.revision, pol}),
        });
        if (!response.ok) {
            const body = await response.json();
            throw Object.assign(new Error(body.error), {result: body});
        }
        download = URL.createObjectURL(await response.blob());
        const link = document.createElement('a');
        link.href = download;
        link.download = response.headers.get('Content-Disposition').match(/filename="?([^";]+)/)?.[1] || 'scans.json';
        link.click();
        message('');
    } catch (error) {
        failed(error);
    } finally {
        if (download) setTimeout(() => URL.revokeObjectURL(download), 1000);
        busy = false;
        paintControls();
    }
});
$('menu-members').addEventListener('click', async () => {
    const key = `${state.id}/${pair}/${row().bbc}/members`;
    const number = requestNumber;
    const valid = () => number === requestNumber;
    try {
        await previewJob;
        if (!valid()) return;
        if (membersPlot.key !== key || !membersPlot.data) {
            const result = await call('preview', {view: 'scan', pol, pair, parts: ['members']}, valid);
            if (!result || !valid()) return;
            membersPlot.fill(result.plots.members, key);
        }
        $('members-heading').textContent = `Scan ${selected().number} · BBC ${row().bbc}`;
        $('members-dialog').showModal();
    } catch (error) { if (valid()) failed(error); }
});
function showProperties() {
    if (!state) return;
    const fields = [['Source', state.source], ['Archive', state.filename], ['Date (UTC)', state.utc], ['MJD', state.mjd],
        ['Observing mode', observingLabel(state.observing_mode)], ['Pairs', state.pairs.length],
        ...state.bbcs.map(bbc => [`BBC ${bbc.slot}`, `${bbc.rest_mhz} MHz · ${bbc.velocity_kms} km/s`])];
    $('properties-data').replaceChildren(...fields.flatMap(([label, value]) => {
        const dt = document.createElement('dt'), dd = document.createElement('dd');
        dt.textContent = label; dd.textContent = value; return [dt, dd];
    }));
    $('properties-dialog').showModal();
}
$('properties').addEventListener('click', showProperties);
$('menu-properties').addEventListener('click', showProperties);
for (const button of document.querySelectorAll('[data-theme-choice]')) button.addEventListener('click', () => {
    document.documentElement.dataset.theme = button.dataset.themeChoice;
    localStorage.setItem('ssddr-appearance', button.dataset.themeChoice);
    for (const item of plots) item.draw();
});
for (const menu of document.querySelectorAll('.menubar details')) menu.addEventListener('click', event => {
    if (event.target.closest('button')) menu.open = false;
});
document.addEventListener('click', event => {
    for (const menu of document.querySelectorAll('.menubar details[open]')) if (!menu.contains(event.target)) menu.open = false;
});
function stageExport() {
    if (workspaceVisible) resume();
    navigate('Export');
    if (!state.export_block) $('export').click();
}
$('menu-export').addEventListener('click', stageExport);
$('download').addEventListener('click', event => { if (busy) event.preventDefault(); });
$('export').addEventListener('click', async () => {
    if (busy) return;
    busy = true; ++requestNumber; paintControls(); message('Writing FITS…');
    try {
        const result = await call('export', {});
        $('download').href = result.download;
        $('download').hidden = false;
        $('exported-name').value = result.filename || 'reduced.fits';
        exported = true;
        message('Current FITS is ready to download.');
    } catch (error) { failed(error); }
    finally { busy = false; paintControls(); }
});
document.addEventListener('keydown', event => {
    if (workspaceVisible || busy || event.ctrlKey || event.altKey || event.metaKey || event.target.closest('input, select, dialog')) return;
    const key = event.key.toLowerCase();
    if (key === 'arrowleft' && mode === 'scan') advancePair(-1);
    else if (key === 'arrowright' && mode === 'scan') advancePair(1);
    else if (key === 'k' && mode === 'scan') $('accept').click();
    else if (key === 'd' && mode === 'scan') $('discard').click();
    else if (key === 'n' && mode === 'scan') $('summary-tab').click();
    else if (key === 'n' && mode === 'final') $('confirm').click();
    else if (key === 'p') backToWorkspace();
    else if (mode === 'scan' && /^[1-9t]$/.test(key) && !busy) {
        const fit = fitStatus();
        if (fit) command('fit_scan', {bounds: fit.bounds, degree: key === 't' ? 10 : Number(key), edge: fit.edge});
    }
    else if (mode !== 'combined' && ['f', 'r', 'z'].includes(key)) changeTool({f: 'fit', r: 'edit', z: 'pan'}[key]);
    else if (key === 'enter' && mode !== 'combined' && !event.target.closest('button, summary')) $('apply-tool').click();
    else if (key === 'b') $('reset-view').click();
    else if (key === 'escape') changeTool(tool);
    else return;
    event.preventDefault();
});
if (state) resume(); else paintControls();

import {automation, reducing, inspect} from './automation.js';
import {clickBound, complete, maxIntervals, setBound} from './review_intervals.js';
import {SpectrumPlot} from './review_plot.js';

const $ = id => document.getElementById(id);
const form = $('archive-form');
const restPolicy = $('rest-policy');
const policyKey = 'ssddr-rest-policy';
const policyName = value => [...restPolicy.options].find(option => option.value === value)?.text ?? 'Unknown';
try {
    const saved = localStorage.getItem(policyKey);
    if ([...restPolicy.options].some(option => option.value === saved)) restPolicy.value = saved;
} catch { /* Storage is optional. */ }
function describePolicy() {
    $('rest-help').textContent = restPolicy.selectedOptions[0].title +
        ' Applies to new preparations. Reset an existing reduction to change its policy.';
}
describePolicy();
restPolicy.addEventListener('change', () => {
    describePolicy();
    try { localStorage.setItem(policyKey, restPolicy.value); } catch { /* Keep this page’s selection. */ }
});

function restDetails(item) {
    const hands = ['LHC', 'RHC'].map(pol => item.bbcs.find(b => b.slot === item.selected_bbc[pol]));
    const [left, right] = hands;
    const warnings = [];
    const fields = [['Rest frequency handling', policyName(item.rest?.policy)]];
    if (item.rest) fields.push(['Registry version', item.rest.version], ['REST reference', 'First scan']);
    hands.forEach((bbc, index) => {
        if (!bbc?.rest) return;
        const pol = index ? 'RHC' : 'LHC';
        const r = bbc.rest;
        const mhz = value => value == null ? 'Unavailable' : value.toFixed(6) + ' MHz';
        fields.push([pol + ' transition', r.label + ' · ' + r.match],
            [pol + ' declared REST', mhz(r.declared_mhz)], [pol + ' effective REST', mhz(bbc.rest_mhz)],
            [pol + ' correction', (r.correction_hz > 0 ? '+' : '') + r.correction_hz + ' Hz'],
            [pol + ' laboratory reference', mhz(r.laboratory_hz == null ? null : r.laboratory_hz / 1e6)]);
        if (r.declared_label !== r.label) fields.push([pol + ' declared transition', r.declared_label]);
        for (const warning of r.warnings) warnings.push(pol + ' · ' + warning);
    });
    if (left && right) {
        if (left.rest?.label !== right.rest?.label) warnings.push('Conflicting polarization transitions');
        if (left.rest_mhz !== right.rest_mhz) warnings.push('Different effective REST settings');
    }
    return {fields, warnings};
}
const review = form.action;
const openViewer = $('open-viewer');
let product, expiryTimer;
const selectionTools = window.frameElement?.viewerCredentials && $('viewer-selection');
const archiveProduct = window.frameElement?.archiveCredentials && $('archive-product');
const products = new Map();
const chosen = new Map();
let productRequest = 0, checkingProducts = false, selectionTimer;
const headers = {'X-CSRF-Token': form.dataset.csrf};
const stages = [...document.querySelectorAll('[data-stage]')];
const tools = [...document.querySelectorAll('[data-tool]')];
const status = $('status');
const entries = new Map(JSON.parse($('initial').textContent).map(item => [item.id, item]));
let selectedEntry = entries.keys().next().value;
let openWhenReady;
const pollingStarts = new Set();
const submittingStarts = new Set();
const isStarting = item => ['queued', 'preparing'].includes(item?.job?.status);
let state;
let pol = 'LHC';
let mode = 'scan';
let pair;
let workspaceVisible = true;
let defaultMode = form.dataset.mode;
let defaultCalibration = true;
let tool = 'fit';
let selectionMethod = 'click';
let pending = [];
let intervalSnapshot;
let finalFitPending = [];
let finalSelectionKey;
let selectionVersion = 0;
let threshold = null;
let requestNumber = 0;
let baselineWarningView;
let busy = false;
let lastPlots;
let renderedPair, renderedPol, renderedRevision, renderedObservation;
let previewJob;
let displayedScan, displayedStack, displayedPair, diagnosticsKey;
const scanCache = new Map();
const stackCache = new Map();
const views = new Map();
const bbcControls = [['bbc-lhc', 'LHC'], ['bbc-rhc', 'RHC']];
const channelSelection = {range: addRange, bound: addBound};
const overview = new SpectrumPlot($('overview'), channelSelection);
const plot = new SpectrumPlot($('primary'), channelSelection);
const finalPlot = new SpectrumPlot($('final-plot'), channelSelection);
const stackPlot = new SpectrumPlot($('stack-plot'));
const tsysPlot = new SpectrumPlot($('temperature'), null, locatePair);
const amplitudePlot = new SpectrumPlot($('amplitude'), null, inspectAmplitude);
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

function rememberOutline(next) {
    const {pairs, diagnostics, polarizations, compatible, ...outline} = next;
    outline.observing_mode = requestedMode(next);
    entries.set(next.id, outline);
}

function rememberState(next) {
    if (product && (product.id !== next.id || product.revision !== next.revision || !next.completed)) {
        setProduct(null);
    }
    state = next;
    rememberOutline(next);
}

function activeEntry() {
    return workspaceVisible ? entries.get(selectedEntry) : state;
}

function viewMemory() {
    if (!views.has(state.id)) views.set(state.id, {pairs: {}, revisiting: new Set()});
    return views.get(state.id);
}

function forgetEntry(id) {
    entries.delete(id);
    if (selectedEntry === id) selectedEntry = entries.keys().next().value;
    clearReduction(id);
}

function clearReduction(id) {
    if (openWhenReady === id) openWhenReady = undefined;
    views.delete(id);
    for (const cache of [scanCache, stackCache, ...plots.flatMap(plot => [plot.camera, plot.vertical, plot.hiddenSeries])]) {
        for (const key of cache.keys()) if (key.startsWith(id + '/')) cache.delete(key);
    }
    if (state?.id === id) {
        finalSelectionKey = intervalSnapshot = threshold = null;
        pending = [];
        finalFitPending = [];
        renderedObservation = undefined;
        scanFeedback();
        setProduct(null);
        ++requestNumber;
        state = undefined;
        workspaceVisible = true;
        clearPlots();
        $('exported-name').value = '';
    }
}

async function json(url, options, valid = () => true, send = fetch) {
    for (let attempt = 0; attempt < 30 && valid(); attempt++) {
        const response = await send(url, options);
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

function callEntry(entry, operation, data = {}, valid, method = 'POST') {
    return json(`${review}/${entry.id}${operation ? '/' + operation : ''}`, {
        method, headers: {...headers, 'Content-Type': 'application/json'},
        body: JSON.stringify({revision: entry.revision, ...data}),
    }, valid);
}

function call(operation, data, valid) {
    return callEntry(state, operation, data, valid);
}

function row() { return state.polarizations[pol]; }
function selected() { return state.pairs.find(item => item.id === pair); }
function decision() { return row().decisions[pair] || {status: 'undecided', edits: [], fit: null}; }
function requestedMode(item) { return item?.mode_info?.requested.replace('_', '-') ?? item?.observing_mode ?? defaultMode; }
function observingLabel(item) {
    return item.mode_info?.label ?? {auto: 'Auto', 'frequency-switch': 'FS', 'on-off': 'ON/OFF'}[item.observing_mode];
}
function modeDetails(info) {
    if (!info) return '';
    return ['Requested ' + info.requested + ' · suggested ' + info.suggestion, info.label, info.reason,
        ...info.detection.slots.map(slot => 'BBC ' + slot.slot + ' · ' + slot.usable_pairs + ' usable pairs · ' + slot.reason +
            ' · shift ' + (slot.displacement ?? '—') + ' · opposite ' + asNumber(slot.opposite_score) +
            ' · positive ' + asNumber(slot.positive_score))
    ].join('\n');
}
function fitStatus() { return decision().fit || row().scan_fit; }
function asNumber(value, places = 3) { return Number.isFinite(value) ? value.toFixed(places) : '—'; }
function calibrationLabel(settings) {
    const method = settings.table || 'MANUAL';
    return settings.factor === null ? 'Antenna temperature · K' : `${settings.factor} Jy/K · ${method}`;
}

function paintArchiveSelection() {
    const item = entries.get(selectedEntry);
    for (const row of $('archive-rows').rows) {
        row.setAttribute('aria-selected', String(row.dataset.observation === selectedEntry));
    }
    $('archive-name').textContent = item?.filename || '';
    const starting = isStarting(item);
    automatic.paint(busy, starting || submittingStarts.has(item?.id));
    const queued = item?.job?.status === 'queued';
    $('observation-preparation').hidden = !starting;
    $('preparation-stage').textContent = queued ? 'Queued' : 'Preparing observation…';
    $('preparation-archive').textContent = starting ? item.filename : '';
    $('open-archive').querySelector('span:last-child').textContent = item?.prepared ? 'Resume reduction'
        : starting ? 'Open when ready' : 'Start reduction';
    $('open-archive').disabled = busy || !item || submittingStarts.has(item.id)
        || reducing(item) || (starting && openWhenReady === item.id);
    $('remove-archive').disabled = busy || !item || submittingStarts.has(item.id);
    $('archive').disabled = busy;
    $('disable-all').disabled = busy || !entries.size || submittingStarts.size > 0;
    $('observing-mode').disabled = busy || Boolean(item?.prepared) || starting || reducing(item);
    $('observing-mode').options[0].hidden = !item || item.prepared;
    $('observing-mode').value = item && !item.prepared && !item.mode_override && item.observing_mode === 'auto'
        ? 'inherit' : item?.observing_mode ?? defaultMode;
    $('download-all').disabled = busy;
    paintEntryActions();
}

function paintEntryActions() {
    const item = activeEntry();
    const tools = $('observation-tools');
    const container = workspaceVisible ? document.querySelector('.workspace-tools') : $('active-tools');
    if (tools.parentNode !== container) container.prepend(tools);
    $('disable-tables').disabled = busy || isStarting(item) || reducing(item);
    $('disable-tables').checked = item ? !(item.automatic_calibration || item.calibrated) : !defaultCalibration;
    $('reset-reduction').disabled = busy || !item || submittingStarts.has(item.id) || !(item.prepared || item.job || reducing(item));
    $('menu-properties').disabled = !item?.prepared;
    $('advanced-mode').value = requestedMode(item);
    $('advanced-mode').disabled = busy || isStarting(item) || reducing(item) || (workspaceVisible && Boolean(item?.prepared));
    const currentPol = workspaceVisible ? (item?.stage === 'Export' ? 'LHC' : item?.stage) : pol;
    const tablesDisabled = busy || !item?.prepared || item.retired_tables?.[currentPol];
    $('menu-tables').disabled = $('menu-fetch-tables').disabled = Boolean(tablesDisabled);
    $('download').disabled = $('menu-export').disabled = busy || !item?.completed;
}

function needsReview(item) {
    return item.job?.status === 'failed' || ['failed', 'cancelled'].includes(item.automatic?.status) ||
        item.automatic?.warning || item.automatic?.needs_review || item.grid_warning || item.needs_finalization ||
        Object.keys(item.calibration_warnings || {}).length || (item.prepared && restDetails(item).warnings.length);
}

function showIssue(item) {
    const attempt = item.automatic;
    const issue = attempt?.issue;
    const info = attempt?.mode_info;
    $('issue-title').textContent = [item.filename, issue?.pol, issue && 'BBC ' + issue.bbc].filter(Boolean).join(' · ');
    const lines = [item.job?.error, attempt?.status === 'cancelled' && 'Cancelled', info && modeDetails(info)];
    if (issue?.reasons) {
        lines.push('No accepted pairs', ...issue.reasons.map((reason, i) => `Pair ${i + 1} · ${reason}`));
    } else lines.push(attempt?.error);
    if (attempt?.status === 'failed') lines.push(item.prepared
        ? 'The failed attempt did not replace the previous reduction.'
        : 'No draft was saved. Start manual reduction from LHC to review the RAW.');
    lines.push(attempt?.warning, item.grid_warning, ...Object.keys(item.calibration_warnings || {}).map(name => calibrationEpochMessage(item, name)));
    $('issue-details').textContent = lines.filter(Boolean).join('\n\n');
    $('issue-dialog').showModal();
}

function filterArchive() {
    const review = $('needs-review').checked;
    let first, count = 0;
    for (const line of $('archive-rows').rows) {
        const item = entries.get(line.dataset.observation);
        const issue = needsReview(item);
        if (issue) count++;
        line.hidden = review && !issue;
        if (!line.hidden && !first) first = item;
    }
    const selected = entries.get(selectedEntry);
    if (!selected || (review && !needsReview(selected))) {
        selectedEntry = first?.id;
        openWhenReady = undefined;
    }
    $('issue-count').textContent = '(' + count + ')';
    $('empty-review').hidden = !review || !!first;
    paintArchiveSelection();
}

for (const input of document.querySelectorAll('[name=queue-filter]')) {
    input.addEventListener('change', filterArchive);
}

function paintArchive() {
    const items = [...entries.values()];
    $('archive-rows').replaceChildren(...items.map(item => {
        const statusIndex = item.completed ? 2 : item.prepared ? 1 : 0;
        const jobLabel = {queued: 'Queued', preparing: 'Preparing observation…', failed: 'Preparation failed'}[item.job?.status];
        const autoLabel = {queued: 'Queued', running: 'Reducing…', failed: 'Auto failed', cancelled: 'Cancelled'}[item.automatic?.status];
        const lifecycle = ['Not started', 'In progress', 'Completed'][statusIndex];
        const label = item.prepared && autoLabel ? lifecycle + ' · ' + autoLabel : autoLabel || jobLabel || lifecycle;
        const cells = [item.filename, label,
            item.mode_info?.label || item.automatic?.mode_info?.label ||
                (item.automatic?.status === 'failed' ? 'Unresolved' : observingLabel(item)), item.source || '',
            item.needs_finalization ? 'Needs finalization' : item.stage === 'Export' ? 'Final spectra' : item.stage ?
                `${item.stage} · ${item.summary ? 'Final-spectrum editing' : 'Scan selection'}` : '',
            item.automatic_calibration ? 'On' : item.calibrated ? 'Override' : 'Off'];
        const line = document.createElement('tr');
        line.dataset.observation = item.id;
        line.tabIndex = 0;
        for (const cell of cells) {
            const element = document.createElement('td');
            element.textContent = cell;
            line.append(element);
        }
        line.cells[2].title = modeDetails(item.mode_info || item.automatic?.mode_info);
        if (selectionTools) {
            if (item.completed) line.cells[4].append(item.calibrated ? ' · Jy' : ' · K');
            const check = document.createElement('input');
            check.type = 'checkbox';
            check.value = item.id;
            check.setAttribute('aria-label', `Select ${item.filename} for ${archiveProduct ? 'viewer or archive' : 'RT4SV++ Online'}`);
            line.cells[0].prepend(check);
        }
        const statusCell = line.cells[1];
        statusCell.firstChild.before($('archive-status-icons').content.children[statusIndex].cloneNode());
        const problem = item.automatic?.error || item.automatic?.warning || item.job?.error || item.grid_warning;
        if (problem) {
            const issue = item.automatic?.issue;
            const hint = document.createElement('div');
            hint.className = 'auto-failure';
            const applied = item.automatic?.mode_info?.label;
            const context = item.prepared && applied && applied !== item.mode_info?.label ? 'Attempt ' + applied : '';
            const reason = issue?.reasons ? 'No accepted pairs · ' + issue.reasons[0].split(' · ')[0].replace(/^Scan \d+, BBC slot \d+, /, '') : problem;
            const brief = reason.length > 130 ? reason.slice(0, 129) + '…' : reason;
            hint.textContent = [context, issue?.pol, issue && 'BBC ' + issue.bbc, brief].filter(Boolean).join(' · ');
            const button = document.createElement('button');
            button.type = 'button';
            button.textContent = issue ? 'Review ' + issue.pol : 'Review issue';
            button.addEventListener('click', () => showIssue(item));
            line.cells[4].append(hint, button);
        }
        if (item.prepared) {
            const issues = restDetails(item).warnings;
            if (issues.length) {
                const warning = document.createElement('div');
                warning.className = 'rest-note';
                warning.textContent = '⚠ ' + issues.join(' · ');
                line.cells[4].append(warning);
            }
        }
        const warnings = Object.keys(item.calibration_warnings || {});
        if (warnings.length) {
            const warning = $('archive-calibration-warning').content.firstElementChild.cloneNode(true);
            warning.lastElementChild.textContent = `${warnings.join(' and ')} outside calibration coverage`;
            warning.title = warnings.map(name => calibrationEpochMessage(item, name)).join('\n');
            line.cells[4].append(warning);
        }
        return line;
    }));
    const completed = items.filter(item => item.completed).length;
    const pending = items.filter(item => !item.prepared && !isStarting(item) && !reducing(item)).length;
    const queued = items.filter(item => item.job?.status === 'queued' || (!item.prepared && item.automatic?.status === 'queued')).length;
    $('workspace-counts').textContent = `Not started ${pending}   ·   Queued ${queued}   ·   In progress ${items.length - completed - pending - queued}   ·   Completed ${completed}`;
    filterArchive();
    paintSelection();
}

function desktopValues() {
    $('scan-mode').textContent = {fit: 'Polynomial fit', edit: 'Channel removal', pan: 'Zoom', threshold: 'Automatic mode'}[tool];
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
    if (baselineWarningView && baselineWarningView !== fitView()) clearBaselineWarning();
    $('welcome').hidden = !workspaceVisible;
    $('workspace').hidden = workspaceVisible || !state;
    $('open-archive').disabled = busy || !entries.has(selectedEntry);
    $('menu-workspace').disabled = workspaceVisible || !state;
    paintEntryActions();
    $('menu-scans').disabled = busy || workspaceVisible || mode !== 'scan';
    $('menu-fit-settings').disabled = workspaceVisible || mode === 'combined';
    $('menu-members').disabled = busy || workspaceVisible || mode !== 'scan' || !row().bbc;
    $('bbc-lhc-controls').hidden = $('bbc-rhc-controls').hidden = workspaceVisible || mode !== 'scan';
    if (openViewer) openViewer.disabled = busy;
    paintArchiveProduct();
    if (workspaceVisible) paintArchive();
    else $('observation-preparation').hidden = true;
    if (!state || workspaceVisible) return;
    const combined = mode === 'combined', scan = mode === 'scan', settings = row();
    $('observation').title = modeDetails(state.mode_info);
    $('observation').textContent = observingLabel(state) + ' · ' + `${state.source} · ${state.filename} · ${combined ? `${state.completed ? 'Completed · ' : ''}Final spectra` : `${pol} · ${scan ? 'Scan selection' : 'Final-spectrum editing'}`}`;
    $('show-proposals').hidden = !state.automation || (!combined && !settings.proposals);
    $('work-title').textContent = combined ? 'Final spectra' : scan ? `${pol} · Pair ${selected().number}` : `${pol} · Stack summary`;
    $('view-tabs').hidden = mode !== 'final';
    $('properties').hidden = !combined;
    const issues = restDetails(state).warnings;
    $('rest-warning').hidden = !issues.length;
    $('rest-warning').textContent = '⚠ ' + issues[0] + (issues.length > 1 ? ' …' : '');
    $('rest-warning').title = issues.join('\n');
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
        $('export-calibration').textContent = ['LHC', 'RHC'].map(name => {
            const current = state.polarizations[name];
            return current.confirmed ? `${name} · BBC ${current.bbc} · ${calibrationLabel(current)}` : '';
        }).filter(Boolean).join('     /     ');
        return;
    }
    const bbc = state.bbcs.find(item => item.slot === settings.bbc);
    $('polarization-label').textContent = scan
        ? `${pol} · BBC ${settings.bbc ?? '—'} · Pair ${selected().number}/${state.pairs.length}`
        : `${$('work-title').textContent} · BBC ${settings.bbc ?? '—'}`;
    $('default-note').textContent = settings.bbc ? '' : state.default_note || 'Select the BBC in Advanced.';
    $('default-note').hidden = Boolean(settings.bbc);
    for (const [id, name] of bbcControls) {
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
    if (scan) {
        const pending = pendingPairs(settings);
        const status = decision().status;
        $('pair-progress').textContent = (status === 'undecided' ? 'Pending' : status === 'accepted' ? 'Accepted' : 'Rejected') +
            ` · ${settings.order.length} accepted\n${state.pairs.length - pending.length} decided · ${pending.length} pending`;
        $('next-pending').disabled = busy || !pending.some(item => item.id !== pair);
    }
    $('summary-tab').disabled = busy || !settings.order.length;
    $('decision-panel').hidden = !scan;
    $('summary-panel').hidden = scan;
    $('calibration-panel').hidden = scan;
    $('scan-plots').hidden = !scan;
    $('summary-plots').hidden = scan;
    $('restore-scan').hidden = !scan;
    $('restore-final').hidden = scan;
    $('decision-status').textContent = fitStatus() ? `Current decision · ${decision().status}` : 'Fit a continuum baseline to enable acceptance.';
    const quality = settings.tsys?.[pair];
    $('tsys-status').hidden = !scan || !quality?.display;
    $('tsys-status').textContent = quality?.display?.replaceAll('\n', ' · ') || '';
    $('tsys-status').title = quality?.summary || '';
    $('tsys-limit').title = quality?.hard_rejected
        ? 'This pair remains rejected at any upper limit. Other pairs can still be reviewed.'
        : 'Maximum per raw scan for this polarization. Set 0 for automatic by transition.';
    $('tsys-status').classList.toggle('danger', !!quality?.reason);
    const limit = $('tsys-limit');
    const limitKey = JSON.stringify([state.id, pol, bbc, settings.max_tsys_k]);
    if (limit.dataset.key !== limitKey) {
        limit.dataset.key = limitKey;
        limit.value = settings.max_tsys_k || 0;
    }
    limit.disabled = $('tsys-apply').disabled = $('tsys-auto').disabled = busy || !bbc;
    $('accept').disabled = busy || !fitStatus() || !bbc || !!quality?.reason;
    $('reject').disabled = busy || decision().status !== 'accepted';
    $('discard').disabled = busy || !bbc;
    $('previous-pair').disabled = $('next-pair').disabled = busy;
    $('restore-scan').disabled = busy || !decision().edits.length;
    $('restore-final').disabled = busy || !settings.final.length;
    $('kelvin').disabled = busy || settings.factor === null;
    $('use-tables').disabled = busy || !bbc || !settings.calibration_band;
    $('use-tables').querySelector('span:last-child').textContent = tableAvailable() ? 'Use calibrations' : 'Get calibration tables';
    $('manual-factor').disabled = busy;
    $('factor').disabled = busy;
    $('calibration-form').querySelector('button[type="submit"]').disabled = busy;
    const note = bbc && !settings.calibration_band && settings.factor === null
        ? 'The spectrum stays in K unless you enter a manual Jy/K coefficient.' : '';
    $('calibration-status').classList.toggle('danger', Boolean(settings.calibration_block));
    $('calibration-status').hidden = scan || !(settings.calibration_block || note);
    $('calibration-status').textContent = settings.calibration_block || note;
    paintConfirm();
    $('confirm').querySelector('span:last-child').textContent = `Confirm ${pol}`;
    $('stack-order').textContent = settings.order.map(id => state.pairs.find(item => item.id === id).number).join(' → ') || 'No accepted pairs';
    document.querySelector('[data-tool="fit"] span:last-child').textContent = scan ? 'Fit polynomial mode' : 'Fit Polynomial';
    document.querySelector('[data-tool="pan"]').hidden = scan;
    document.querySelector('[data-tool="threshold"]').hidden = !scan;
    $('threshold-preview').hidden = $('threshold-panel').hidden = !scan || tool !== 'threshold';
    $('reset-view').hidden = scan;
    for (const button of tools) button.disabled = busy || !bbc;
    if (scan && tool === 'threshold') paintThreshold();
    desktopValues();
}

function paintConfirm() {
    const settings = row();
    $('confirm').disabled = mode !== 'final' || busy || !settings.summary || !settings.order.length ||
        Boolean(settings.calibration_block) || !lastPlots?.calibrated;
}

function showSupport(info) {
    const label = $('baseline-support');
    label.hidden = !info || mode === 'combined';
    if (label.hidden) return;
    const source = {saved: 'Saved', manual: 'Manual', model: 'Model', default: 'Default'}[info.origin];
    label.classList.toggle('risky', info.risky);
    label.textContent = (info.risky ? 'Review extrapolation · ' : '') +
        `${source} · order ${info.degree} · ${info.count}/${info.channels} channels within ${info.first}–${info.last} · ` +
        `${(100 * info.outside).toFixed(1)}% extrapolated`;
}

function clearPlots() {
    showSupport(null);
    lastPlots = null;
    $('calibration-epoch-warning').hidden = true;
    displayedScan = displayedStack = displayedPair = diagnosticsKey = undefined;
    for (const item of plots) item.fill(null);
}

function markers() {
    if (!state || mode === 'combined') return [];
    const marks = [];
    if (mode === 'scan') {
        for (const step of decision().edits) for (const bounds of step) marks.push({tool: 'edit', bounds});
    } else if (tool !== 'fit') {
        for (const interval of finalFitPending) if (complete(interval)) marks.push({tool: 'fit', bounds: interval.bounds});
    }
    for (const interval of pending) {
        const bounds = interval.bounds.filter(Number.isFinite);
        if (bounds.length) marks.push({tool, bounds});
    }
    return marks;
}

function thresholdDecision(value, index) {
    return !row().tsys?.[state.pairs[index].id]?.reason && Number.isFinite(value) && value < threshold ? 'accepted' : 'rejected';
}

function paintThreshold() {
    const values = state.diagnostics?.amplitude[row().bbc - 1] || [];
    const proposed = state.pairs.map((item, index) => {
        const decision = row().decisions[item.id]?.status;
        return decision && decision !== 'undecided' ? null : thresholdDecision(values[index], index);
    });
    const undecided = proposed.filter(Boolean).length;
    const accepted = proposed.filter(value => value === 'accepted').length;
    $('threshold-preview').textContent = threshold === null ? 'Only undecided scans are eligible.' :
        `${asNumber(threshold)} K · ${accepted} to accept · ${undecided - accepted} to reject. Earlier decisions are kept.`;
    $('apply-threshold').disabled = busy || threshold === null || !undecided || !row().bbc;
    for (const [index, button] of [...$('pair-list').children].entries()) {
        const decision = row().decisions[button.dataset.pair]?.status;
        button.lastElementChild.textContent = threshold !== null && proposed[index]
            ? (proposed[index] === 'accepted' ? 'Would accept' : 'Would reject')
            : decision || 'undecided';
    }
}

function showDiagnostics(key) {
    const data = state.diagnostics;
    if (!data) return;
    const slot = row().bbc - 1;
    const index = selected().number - 1;
    const temperature = data.tsys.map(item => item[slot]);
    const thresholdMode = tool === 'threshold';
    const cut = thresholdMode ? threshold : null;
    const values = data.amplitude[slot];
    const styles = state.pairs.map((item, i) => {
        const status = row().decisions[item.id]?.status;
        return cut !== null && (!status || status === 'undecided') ? thresholdDecision(values[i], i) : status;
    });
    const signature = JSON.stringify([key, pair, slot, styles, thresholdMode, cut]);
    if (signature === diagnosticsKey) return;
    diagnosticsKey = signature;
    const cursor = data.pair_hours[index];
    const timeMargin = (data.scan_hours.at(-1) - data.scan_hours[0]) * 0.03;
    const domain = [data.scan_hours[0] - timeMargin, data.scan_hours.at(-1) + timeMargin];
    const active = {name: 'Current scan', points: true, color: '--cursor-color', size: 3.5};
    const leftMargin = 62;
    tsysPlot.fill({x: data.scan_hours, axis: '', unit: 'Tsys (K)', cursor, domain, leftMargin, traces: [
        ...state.bbcs.filter(bbc => bbc.slot !== row().bbc).map(bbc => ({
            name: `BBC ${bbc.slot}`, samples: data.tsys.map(item => item[bbc.slot - 1]), points: true, size: 2,
        })),
        {name: `BBC ${row().bbc}`, samples: temperature, points: true, color: '--accepted', size: 2},
        {...active, x: data.scan_hours.slice(index * 2, index * 2 + 2), samples: temperature.slice(index * 2, index * 2 + 2)},
    ]}, `${key}/tsys`);
    amplitudePlot.fill({x: data.pair_hours, axis: 'Hours since start', unit: 'Original amplitude sum (K)',
        cursor, domain, leftMargin, thresholdMode, threshold: cut, traces: [
        {name: 'Amplitude', samples: values, points: true, colors: styles.map(value =>
            value === 'accepted' ? '--accepted' : value === 'rejected' ? '--rejected' : '--blue')},
        {...active, x: [cursor], samples: [data.amplitude[slot][index]]},
    ]}, `${key}/amplitude`);
}

function showPlots(data) {
    lastPlots = data;
    showSupport(data.support);
    if (mode === 'combined') {
        combinedPlot.fill(data.combined || data.LHC || data.RHC, `${state.id}/export`);
    } else {
        const [spectrum, ...overlays] = data.calibrated.traces;
        const factor = data.calibration.factor;
        const label = factor === null ? '' : `${factor} Jy/K`;
        const display = {...data.calibrated, unit: label ? 'Flux density (Jy)' : 'Antenna temperature (K)',
            traces: [{...spectrum, legendLabel: label ? `Current spectrum · ${label}` : spectrum.name}, ...overlays]};
        finalPlot.fill(display, `${state.id}/${pol}/final`);
        epochPlot.legend.hidden = !label;
        epochPlot.fill({...data.epoch, traces: data.epoch.traces.map(trace =>
            trace.name === 'Observation epoch' && label ? {...trace, legendLabel: `Observation epoch · ${label}`} : trace
        )}, `${state.id}/${pol}/mjd`);
        const warning = calibrationEpochMessage(state, pol);
        $('calibration-epoch-warning-text').textContent = warning;
        $('calibration-epoch-warning').hidden = !warning;
        paintConfirm();
    }
    syncTools();
}

function datedMjd(mjd) {
    const date = new Date((mjd - 40587) * 86400000);
    return Number.isNaN(date.getTime()) ? `MJD ${mjd}` : `${date.toISOString().slice(0, 10)} (MJD ${mjd})`;
}

function calibrationEpochMessage(item, name) {
    const warning = item.calibration_warnings?.[name];
    if (!warning) return '';
    const {observation_mjd, coverage, endpoint_mjd} = warning;
    const [first, last] = coverage;
    const endpoint = observation_mjd < first ? 'first' : 'last';
    const observed = item.utc.slice(0, 10);
    return `${name} observation on ${observed} UTC (calibration MJD ${observation_mjd}) is outside the table range. ` +
        `Coverage is ${datedMjd(first)} through ${datedMjd(last)}. SALSA used the ${endpoint} entry from ${datedMjd(endpoint_mjd)}.`;
}

function scanInputs() {
    const prefix = `${state.id}/${pol}`;
    const id = `${prefix}/${pair}`;
    const signature = JSON.stringify([state.rest, row().bbc, fitStatus(), decision().edits]);
    const order = row().order.map(id => {
        const {fit, edits} = row().decisions[id];
        return [id, fit, edits];
    });
    const stack = JSON.stringify([state.rest, row().bbc, order]);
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
        scanCache.set(inputs.id, {signature: inputs.signature, comparison, support: data.support, rms: statistics.rms, baseline,
            overview: {...unfolded, axis: '', traces},
            detail: {...unfolded, traces: baseline ? [...traces, baseline] : traces}});
        if (scanCache.size > 32) scanCache.delete(scanCache.keys().next().value);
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
    showSupport(scan?.support);
    displayedStack = stack;
    lastPlots = {statistics: {rms: scan?.rms, snr: stack?.snr}};
    if (row().bbc) showDiagnostics(inputs.prefix);
    else { tsysPlot.fill(null); amplitudePlot.fill(null); diagnosticsKey = undefined; }
    desktopValues();
}

function scanFeedback(text = '', retry = false) {
    if ($('scan-preview-note').textContent !== text) $('scan-preview-note').textContent = text;
    $('scan-preview-feedback').hidden = !text;
    $('retry-scan-preview').hidden = !retry;
}

function fitView() {
    if (!state || workspaceVisible || mode === 'combined') return;
    return `${state.id}/${pol}/${row().bbc}/${mode}/${mode === 'scan' ? pair : ''}`;
}

function clearBaselineWarning() {
    baselineWarningView = undefined;
    $('baseline-warning').hidden = true;
    for (const graph of [plot, finalPlot]) graph.canvas.removeAttribute('aria-describedby');
}

function baselineRejected(error, view) {
    if (error.result?.kind !== 'baseline_rejected' || !view) return false;
    if (view !== fitView()) return true;
    baselineWarningView = view;
    const scan = mode === 'scan';
    const graph = scan ? plot : finalPlot;
    const warning = $('baseline-warning');
    graph.canvas.parentElement.before(warning);
    graph.canvas.setAttribute('aria-describedby', warning.id);
    $('baseline-outcome').textContent = `${pol} · ${scan ? 'Scan ' + selected().number : 'Final spectrum'} · Fit rejected.`;
    $('baseline-diagnostic').textContent = error.message;
    warning.hidden = false;
    scanFeedback();
    message('');
    return true;
}

function failed(error, identifier = state?.id) {
    const replacement = error.result?.state || error.result?.entry;
    if (replacement && replacement.id === identifier) {
        entries.set(identifier, replacement);
        // A reset keeps the observation ID. A later preparation has new pair IDs.
        if (!replacement.prepared || (state?.id === identifier && state.pairs[0].id !== replacement.pairs[0].id)) {
            clearReduction(identifier);
        } else if (state?.id === identifier) {
            rememberState(replacement);
            $('exported-name').value = '';
            if (mode === 'combined' && state.stage !== 'Export') {
                pol = state.stage;
                pair = viewMemory().pairs[pol] || state.pairs[0].id;
                mode = row().summary ? 'final' : 'scan';
                changeTool('fit');
            }
            if (mode === 'final' && !row().summary) mode = 'scan';
            clearPlots();
            if (!workspaceVisible) preview();
        }
    } else if (error.result?.kind === 'gone' && identifier) {
        forgetEntry(identifier);
    }
    paintControls();
    message(error.message, 'error');
}

function preview() {
    const number = ++requestNumber;
    const valid = () => number === requestNumber;
    if (!state || workspaceVisible) return;
    const view = fitView();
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
        scanFeedback(parts.includes('scan') ? `Loading scan… · ${pol} · Scan ${selected().number}` : '');
        if (!parts.length) {
            if (status.dataset.kind === 'preview') message('');
            return;
        }
        data.parts = parts;
        if (!parts.includes('scan')) message('Updating stack…', 'preview');
    } else {
        scanFeedback();
        if (mode !== 'combined' && !row().bbc) return;
    }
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
            } else if (valid()) {
                showPlots(result.plots);
                if (data.view === 'combined') await prepareProduct(result, valid);
            }
        } catch (error) {
            if (valid()) {
                $('scan-plots').setAttribute('aria-busy', 'false');
                if (baselineRejected(error, view)) return;
                if (data.parts?.includes('scan') && !['gone', 'stale'].includes(error.result?.kind)) {
                    scanFeedback(`${pol} · Scan ${selected().number} · ${error.message}`, true);
                } else failed(error);
            }
        } finally {
            previewJob = null;
            if (!busy && (received || !valid())) preview();
        }
    })();
}

function syncTools() {
    const marks = markers();
    for (const graph of [overview, plot, finalPlot]) graph.setTool(tool === 'threshold' ? 'pan' : tool, marks, selectionMethod);
    const boundStatus = $('channel-selection-status');
    const start = pending.find(interval => interval.start)?.start;
    boundStatus.hidden = !start || selectionMethod !== 'click';
    boundStatus.textContent = start ? `First bound · Channel ${start.channel}` : '';
}

function changeTool(value) {
    const key = mode === 'final' ? `${state.id}/${pol}` : null;
    if (key !== finalSelectionKey) {
        finalSelectionKey = key;
        finalFitPending = [];
    }
    if (tool === 'threshold' && value !== 'threshold') {
        threshold = null;
        if (mode === 'scan' && !workspaceVisible) paintThreshold();
    }
    tool = value;
    // A tool change cancels a lone plot press, including on the retained final fit.
    if (pending === finalFitPending) finalFitPending = pending.filter(interval => !interval.start);
    pending = mode === 'final' && tool === 'fit' ? finalFitPending : [];
    if (tool === 'fit' && state && mode !== 'combined') {
        const saved = (mode === 'scan' ? fitStatus() : row().final.find(step => step.kind === 'fit')) || row().scan_fit;
        $('degree').value = saved?.degree ?? 10;
        $('edge').value = (saved?.edge ?? 0.01) * 100;
    }
    for (const button of tools) button.setAttribute('aria-pressed', String(button.dataset.tool === tool));
    const editing = tool === 'fit' || tool === 'edit';
    $('channel-selection').hidden = !editing;
    setIntervalEditor(false);
    $('edit-bounds').hidden = !editing;
    $('apply-tool').hidden = tool === 'threshold';
    $('threshold-preview').hidden = $('threshold-panel').hidden = tool !== 'threshold';
    $('default-fit').hidden = tool !== 'fit';
    $('fit-options').hidden = tool !== 'fit';
    $('apply-tool').querySelector('span:last-child').textContent = tool === 'edit' ? 'Perform Removal' : mode === 'scan' ? 'Perform Polyfit' : 'Perform Fit';
    $('tool-title').textContent = tool === 'fit' ? 'Continuum intervals' : 'Channel removal intervals';
    $('tool-hint').textContent = mode === 'scan' ? 'Select two channel bounds on the plot.' : 'Select two velocity bounds (km/s) on the plot.';
    renderIntervals();
    if (state && mode === 'scan' && !workspaceVisible) {
        if (tool === 'threshold') paintThreshold();
        if (row().bbc) showDiagnostics(`${state.id}/${pol}`);
        desktopValues();
    }
}

function setIntervalEditor(open) {
    $('interval-editor').hidden = !open;
    $('edit-bounds').setAttribute('aria-expanded', String(open));
    intervalSnapshot = open ? {
        rows: structuredClone(pending),
        degree: $('degree').value, edge: $('edge').value
    } : null;
    if (open) ($('intervals').querySelector('input') || $('add-interval')).focus();
}

function cancelIntervals() {
    if (!intervalSnapshot || busy) return;
    // Keep the shared final-fit draft array when restoring a cancelled edit.
    pending.splice(0, pending.length, ...intervalSnapshot.rows);
    $('degree').value = intervalSnapshot.degree;
    $('edge').value = intervalSnapshot.edge;
    setIntervalEditor(false);
    renderIntervals();
    $('edit-bounds').focus();
}

function renderIntervals() {
    selectionVersion++;
    $('intervals').replaceChildren(...pending.map((interval, index) => {
        const group = document.createElement('div'); group.className = 'interval-row';
        interval.bounds.forEach((value, side) => {
            const label = document.createElement('label'); label.textContent = side ? 'Last' : 'First';
            const input = document.createElement('input'); input.type = 'number';
            input.setAttribute('aria-label', `Interval ${index + 1}, ${label.textContent}`);
            input.step = mode === 'scan' ? '1' : 'any'; input.value = Number.isFinite(value) ? String(value) : '';
            input.addEventListener('input', () => {
                selectionVersion++;
                // Keep all digits of a velocity endpoint. Firefox can round valueAsNumber.
                setBound(interval, side, input.value === '' ? null : Number(input.value));
                syncTools();
                updateApply();
            });
            label.append(input); group.append(label);
        });
        const remove = document.createElement('button'); remove.type = 'button'; remove.textContent = '×';
        remove.setAttribute('aria-label', `Remove interval ${index + 1}`);
        remove.addEventListener('click', () => {
            pending.splice(index, 1);
            renderIntervals();
            ($('intervals').children[index]?.querySelector('input') || $('add-interval')).focus();
        });
        group.append(remove);
        return group;
    }));
    updateApply();
    syncTools();
}

function updateApply() {
    const savedFit = state && (mode === 'scan' ? fitStatus() : mode === 'final' && row().final.some(step => step.kind === 'fit'));
    $('default-fit').disabled = busy;
    $('apply-tool').disabled = busy || !['fit', 'edit'].includes(tool) || !pending.every(complete) ||
        (!pending.length && !(tool === 'fit' && savedFit));
}

function addRange(a, b) {
    if (busy || pending.length >= maxIntervals) return;
    if (mode === 'scan') {
        a = Math.max(1, Math.ceil(a));
        b = Math.min(state.channels, Math.floor(b));
        if (a > b) { syncTools(); return; }
    }
    // A drag adds a whole interval without changing partially entered rows.
    pending.push({bounds: [a, b]});
    renderIntervals();
    if (intervalSnapshot) $('intervals').lastElementChild.scrollIntoView({block: 'nearest'});
}

function addBound(value, axis) {
    if (busy) return;
    const index = clickBound(pending, value, axis);
    renderIntervals();
    if (intervalSnapshot && index !== undefined) {
        $('intervals').children[index].scrollIntoView({block: 'nearest'});
    }
}

function navigate(stage, view = 'scan', resuming = false, plots = null) {
    if (!state || busy) return;
    workspaceVisible = false;
    const previous = mode;
    mode = stage === 'Export' ? 'combined' : view;
    if (stage !== 'Export') {
        pol = stage;
        pair = viewMemory().pairs[pol] || state.pairs[0].id;
        if (mode === 'scan' && row().summary) viewMemory().revisiting.add(pol);
    }
    if (previous !== mode || mode !== 'scan') clearPlots();
    changeTool(mode === 'combined' ? 'pan' : 'fit');
    paintControls();
    if (plots) showPlots(plots);
    else if (!resuming && mode === 'final' && row().calibration_block) command('summary');
    else preview();
}

function pendingPairs(settings) {
    return state.pairs.filter(item => (settings.decisions[item.id]?.status ?? 'undecided') === 'undecided');
}

function resume() {
    const {pol: previousPol, mode: previousMode} = viewMemory();
    if (state.stage === 'Export' && previousMode !== 'scan' && previousMode !== 'final') {
        navigate('Export');
    } else {
        const restorePol = previousMode !== 'combined' && previousPol && (previousPol === 'LHC' || state.rhc_unlocked);
        const name = restorePol ? previousPol : state.stage;
        if (name === 'Export') navigate('Export');
        else {
            const settings = state.polarizations[name];
            const view = settings.summary && previousMode !== 'scan' ? 'final' : 'scan';
            if (view === 'scan') {
                const pending = pendingPairs(settings);
                const remembered = viewMemory().pairs[name];
                const index = state.pairs.findIndex(item => item.id === remembered);
                const next = pending.find(item => item.number > index) || pending[0];
                if (next) viewMemory().pairs[name] = next.id;
            }
            navigate(name, view, true);
        }
    }
}

function advancePair(step) {
    const length = state.pairs.length;
    selectPair(state.pairs[(selected().number - 1 + step + length) % length].id);
}

function selectPair(id) {
    if (!id || busy) return;
    $('pair-list').closest('details').open = false;
    if (id === pair) return;
    pair = viewMemory().pairs[pol] = id;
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

function inspectAmplitude(hour, value, button) {
    if (tool !== 'threshold') {
        locatePair(hour);
    } else if (!busy && button === 0 && Number.isFinite(value)) {
        threshold = value;
        paintThreshold();
        showDiagnostics(`${state.id}/${pol}`);
    }
}

async function command(action, fields = {}, advance = false) {
    if (busy) return;
    const view = fitView();
    const fitting = action === 'fit_scan' || action === 'fit_final';
    const editVersion = selectionVersion;
    const accepted = mode === 'scan' && decision().status === 'accepted';
    const appliesThreshold = action === 'threshold_scan';
    const resolvesScan = mode === 'scan' &&
        (appliesThreshold || (action === 'accept' || action === 'reject') && decision().status === 'undecided');
    const parts = action === 'accept' || appliesThreshold || (action === 'reject' && accepted) ? ['stack'] :
        ['fit_scan', 'edit_scan', 'reset_scan'].includes(action) ? ['scan'] : null;
    // Keep the committed spectrum and its stack visible until the fit succeeds.
    if (mode === 'scan' && !fitting) {
        const changesScan = parts?.includes('scan');
        const changesStack = appliesThreshold || (action === 'accept' ? !accepted : (action === 'reject' || changesScan) && accepted);
        if (changesScan || changesStack) {
            renderScan(scanInputs(), changesScan ? undefined : displayedScan, changesStack ? undefined : displayedStack);
        }
    }
    busy = true;
    const number = ++requestNumber;
    paintControls();
    updateApply();
    message('Updating observation…');
    let result;
    try {
        await previewJob;
        result = await call('command', {pol, pair, ...fields, action, ...(parts && {parts})});
        if (!result) return;
        rememberState(result.state);
        if (fitting && view === fitView()) clearBaselineWarning();
        if (parts) cacheScan(scanInputs(), result.plots);
        if (!state.export_current) $('exported-name').value = '';
        message('');
    } catch (error) {
        if (number === requestNumber && !baselineRejected(error, view)) failed(error);
    } finally {
        busy = false;
    }
    if (!result) { paintControls(); updateApply(); preview(); return; }
    if (action === 'confirm') {
        navigate(state.stage, state.needs_finalization && state.polarizations[state.stage]?.summary ? 'final' : 'scan');
        return;
    }
    if (action === 'bbc' && fields.pol === pol) {
        pair = viewMemory().pairs[pol] = state.pairs[0].id;
        threshold = null;
    }
    if (action === 'summary') { mode = 'final'; clearPlots(); }
    if (action === 'calibrate') $('calibration-dialog').close();
    if (resolvesScan && state.pairs.every(item => {
        const status = row().decisions[item.id]?.status;
        return status === 'accepted' || status === 'rejected';
    })) {
        if (!row().order.length) {
            paintControls();
            updateApply();
            preview();
            message('All scans were rejected. Accept a scan to make a stack for this polarization.');
            return;
        }
        if (!viewMemory().revisiting.has(pol)) {
            await command('summary');
            return;
        }
    }
    if (action === 'edit_final' || action === 'fit_final') {
        // A completed edit consumes only the draft it submitted.
        if (selectionVersion === editVersion) {
            if (action === 'fit_final') {
                finalFitPending.length = 0;
                $('degree').value = fields.degree;
                $('edge').value = fields.edge * 100;
            } else pending = [];
            renderIntervals();
            if (intervalSnapshot) setIntervalEditor(true);
        }
        paintControls();
        updateApply();
        showPlots(result.plots);
        return;
    }
    if (advance && state.pairs.length > 1) { advancePair(1); return; }
    changeTool(tool);
    paintControls();
    if (result.plots && mode !== 'scan') showPlots(result.plots);
    else preview();
    if (action === 'summary' && row().calibration_block && row().calibration_band && !tableAvailable()) {
        openCalibrationDownload();
    }
    return result;
}

function backToWorkspace() {
    if (busy) return;
    if (state && !workspaceVisible) {
        Object.assign(viewMemory(), {pol, mode});
        selectedEntry = state.id;
    }
    ++requestNumber;
    workspaceVisible = true;
    scanFeedback();
    if (status.dataset.kind === 'preview') message('');
    paintControls();
    refreshProducts();
}

function openReduction(next, firstScan) {
    if (state?.id !== next.id) {
        clearPlots();
        scanCache.clear();
        stackCache.clear();
        $('exported-name').value = '';
    }
    rememberState(next);
    if (firstScan && next.polarizations.LHC.bbc) {
        pol = 'LHC';
        pair = next.pairs[0].id;
        cacheScan(scanInputs(), firstScan);
    }
    message('');
    resume();
}

function watchStart(id) {
    if (pollingStarts.has(id)) return;
    pollingStarts.add(id);
    (async () => {
        while (isStarting(entries.get(id))) {
            await new Promise(resolve => setTimeout(resolve, 300));
            if (!entries.has(id)) return;
            const result = await json(`${review}/${id}/open`, {headers});
            const current = entries.get(id);
            if (!current) return;
            if ((result.state || result.entry).revision < current.revision) continue;
            if (result.state) {
                if (openWhenReady === id && selectedEntry === id && workspaceVisible && !busy) {
                    openWhenReady = undefined;
                    openReduction(result.state, result.plots);
                } else {
                    rememberOutline(result.state);
                    if (workspaceVisible) paintArchive();
                }
                return;
            }
            const changed = entries.get(id).job?.status !== result.entry.job?.status;
            entries.set(id, result.entry);
            if (workspaceVisible && changed) paintArchive();
        }
    })().catch(error => {
        const item = entries.get(id);
        if (!item) return;
        if (error.result?.entry?.revision < item.revision) return;
        if (error.result?.entry) entries.set(id, error.result.entry);
        else if (error.result?.kind === 'gone') forgetEntry(id);
        if (openWhenReady === id) openWhenReady = undefined;
        if (workspaceVisible) {
            paintArchive();
            if (selectedEntry === id) message(error.message, 'error');
        }
    }).finally(() => pollingStarts.delete(id));
}

form.addEventListener('submit', async event => {
    event.preventDefault();
    const item = entries.get(selectedEntry);
    if (busy || !item || reducing(item) || submittingStarts.has(item.id)) return;
    if (!item.prepared) document.querySelector('[name=queue-filter][value=all]').checked = true;
    openWhenReady = item.id;
    if (isStarting(item)) {
        watchStart(item.id);
        paintArchive();
        return;
    }
    submittingStarts.add(item.id);
    if (!item.prepared) entries.set(item.id, {...item, job: {status: 'queued'}});
    paintArchive();
    message('');
    try {
        const result = await callEntry(item, 'open', {
            rest_policy: restPolicy.value, automatic_calibration: item.automatic_calibration,
        });
        if (result.state) {
            if (openWhenReady === item.id && selectedEntry === item.id && workspaceVisible && !busy) {
                openWhenReady = undefined;
                openReduction(result.state);
            }
        } else {
            entries.set(item.id, result.entry);
            watchStart(item.id);
        }
    } catch (error) {
        entries.set(item.id, item);
        if (openWhenReady === item.id) openWhenReady = undefined;
        failed(error, item.id);
    } finally {
        submittingStarts.delete(item.id);
        if (workspaceVisible) paintArchive();
        else paintEntryActions();
    }
});

function archiveTransfer(text, fraction) {
    $('archive-transfer').hidden = false;
    if ($('archive-transfer-stage').textContent !== text) $('archive-transfer-stage').textContent = text;
    $('archive-progress').value = fraction;
    $('archive-transfer-percent').textContent = `${Math.floor(fraction * 100)}%`;
}

function sendArchive(url, options, label) {
    return new Promise((resolve, reject) => {
        const xhr = new XMLHttpRequest();
        const uploading = `Uploading ${label}…`;
        function transferred() { archiveTransfer(`Validating archives… · ${label}`, 1); }
        xhr.open(options.method, url);
        xhr.responseType = 'json';
        for (const [name, value] of Object.entries(options.headers)) xhr.setRequestHeader(name, value);
        xhr.upload.addEventListener('progress', event => {
            if (event.lengthComputable && event.total > 0) {
                if (event.loaded === event.total) transferred();
                else archiveTransfer(uploading, event.loaded / event.total);
            }
        });
        xhr.upload.addEventListener('load', transferred);
        xhr.addEventListener('load', () => resolve({
            ok: xhr.status >= 200 && xhr.status < 300, json: async () => xhr.response || {},
        }));
        xhr.addEventListener('error', () => reject(new Error('The archive upload connection failed.')));
        archiveTransfer(uploading, 0);
        xhr.send(options.body);
    });
}

async function addArchives(files) {
    if (!files.length || busy) return;
    const mode = entries.size ? defaultMode : $('observing-mode').value;
    const enabled = defaultCalibration;
    busy = true;
    message('');
    const errors = $('archive-errors');
    errors.replaceChildren();
    errors.hidden = true;
    paintControls();
    let added = 0, heartbeat;
    const renewActivity = () => json(`${review}/uploads`, {method: 'POST', headers});
    try {
        const {interval_ms: interval} = await renewActivity();
        heartbeat = setInterval(() => renewActivity().catch(() => {}), interval);
        for (const [index, file] of files.entries()) {
            const data = new FormData();
            data.set('archive', file);
            if (mode !== form.dataset.mode) data.set('mode', mode);
            data.set('table_calibration', enabled ? 'on' : 'off');
            const label = `file ${index + 1} of ${files.length} · ${file.name}`;
            try {
                const {entry} = await json(form.action, {method: 'POST', headers, body: data}, undefined,
                    (url, options) => sendArchive(url, options, label));
                entries.set(entry.id, entry);
                if (added === 0) {
                    document.querySelector('[name=queue-filter][value=all]').checked = true;
                    selectedEntry = entry.id;
                }
                added++;
                paintArchive();
            } catch (error) {
                const line = document.createElement('li');
                line.textContent = `${file.name} · ${error.message}`;
                errors.append(line);
                errors.hidden = false;
            }
        }
        message(added ? `Added ${added} observation${added === 1 ? '' : 's'}.` : 'No observations were added.');
    } catch (error) {
        message(error.message, 'error');
    } finally {
        clearInterval(heartbeat);
        $('archive-transfer').hidden = true;
        busy = false;
        paintControls();
    }
}

$('archive').addEventListener('change', event => {
    const files = [...event.target.files];
    event.target.value = '';
    addArchives(files);
});

const dropZone = $('welcome');
const isFileDrag = event => event.dataTransfer?.types.includes('Files');
document.addEventListener('dragover', event => {
    if (!isFileDrag(event)) return;
    event.preventDefault();
    const accepts = workspaceVisible && !busy && dropZone.contains(event.target);
    dropZone.toggleAttribute('data-dragging', accepts);
    event.dataTransfer.dropEffect = accepts ? 'copy' : 'none';
});
dropZone.addEventListener('dragleave', event => {
    if (!dropZone.contains(event.relatedTarget)) dropZone.removeAttribute('data-dragging');
});
document.addEventListener('drop', event => {
    if (!isFileDrag(event)) return;
    event.preventDefault();
    dropZone.removeAttribute('data-dragging');
    if (workspaceVisible && dropZone.contains(event.target)) addArchives([...event.dataTransfer.files]);
});

function selectEntry(event) {
    if (event.target.closest('input, button')) return false;
    const id = event.target.closest('tr[data-observation]')?.dataset.observation;
    if (busy || !id) return false;
    if (selectedEntry !== id) openWhenReady = undefined;
    selectedEntry = id;
    paintArchiveSelection();
    return true;
}
$('archive-rows').addEventListener('click', selectEntry);
$('archive-rows').addEventListener('dblclick', event => { if (selectEntry(event)) form.requestSubmit(); });
$('archive-rows').addEventListener('keydown', event => {
    if ((event.key === ' ' || event.key === 'Enter') && selectEntry(event)) {
        event.preventDefault();
        if (event.key === 'Enter') form.requestSubmit();
    }
});
async function selectMode(event) {
    const item = activeEntry(), requested = event.target.value;
    event.target.closest('details')?.removeAttribute('open');
    if (!item) {
        defaultMode = requested;
        paintArchive();
        return;
    }
    if (busy || isStarting(item) || reducing(item)) return;
    busy = true;
    ++requestNumber;
    paintControls();
    try {
        if (!item.prepared) {
            const reply = await callEntry(item, 'command', {action: 'mode_override',
                mode: requested === 'inherit' ? 'auto' : requested, inherit: requested === 'inherit'});
            entries.set(item.id, reply.entry);
            return;
        }
        const fields = {action: 'observing_mode', mode: requested, pending: Boolean(pending.length)};
        let reply;
        try {
            reply = await callEntry(item, 'command', fields);
        } catch (error) {
            if (error.result?.kind !== 'discard_mode') throw error;
            if (!window.confirm(error.message + ' Restart from the original pairs?')) return;
            reply = await callEntry(item, 'command', {...fields, discard: true});
        }
        if (reply.changed === false) {
            rememberState(reply.state);
        } else {
            clearReduction(item.id);
            busy = false;
            openReduction(reply.state, reply.plots);
        }
    } catch (error) {
        message(error.message, 'error');
    } finally {
        busy = false;
        paintControls();
    }
}
$('observing-mode').addEventListener('change', selectMode);
$('advanced-mode').addEventListener('change', selectMode);
$('remove-archive').addEventListener('click', async () => {
    const item = entries.get(selectedEntry);
    if (!item || busy || submittingStarts.has(item.id)) return;
    if (item.prepared && !window.confirm(`Remove ${item.filename} and discard its reduction work?`)) return;
    busy = true;
    paintControls();
    try {
        await callEntry(item, '', {}, undefined, 'DELETE');
        forgetEntry(item.id);
        message('Observation removed.');
    } catch (error) {
        failed(error, item.id);
    } finally {
        busy = false;
        paintControls();
    }
});
$('menu-open').addEventListener('click', () => { if (!busy) { backToWorkspace(); $('archive').click(); } });
for (const id of ['menu-workspace', 'back-workspace', 'end-reduction']) $(id).addEventListener('click', backToWorkspace);
for (const button of stages) button.addEventListener('click', () => navigate(button.dataset.stage));
for (const button of tools) button.addEventListener('click', () => changeTool(button.dataset.tool));
$('pairs-tab').addEventListener('click', () => navigate(pol));
$('summary-tab').addEventListener('click', () => row().summary ? navigate(pol, 'final') : command('summary'));
$('pair-list').addEventListener('click', event => selectPair(event.target.closest('[data-pair]')?.dataset.pair));
$('previous-pair').addEventListener('click', () => advancePair(-1));
$('next-pending').addEventListener('click', () => {
    const pending = pendingPairs(row());
    selectPair((pending.find(item => item.number > selected().number) || pending[0])?.id);
});
$('next-pair').addEventListener('click', () => advancePair(1));
$('retry-scan-preview').addEventListener('click', preview);
for (const [id, name] of bbcControls) {
    $(id).addEventListener('change', event => {
        if (event.target.value) command('bbc', {slot: Number(event.target.value), pol: name});
        else paintControls();
    });
}
$('reset-view').addEventListener('click', () => { for (const item of plots) item.reset(); });
$('edit-bounds').addEventListener('click', () => setIntervalEditor($('interval-editor').hidden));
$('channel-selection-method').addEventListener('change', event => {
    selectionMethod = event.target.value;
    syncTools();
});
$('menu-fit-settings').addEventListener('click', () => {
    if (tool !== 'fit') changeTool('fit');
    if ($('interval-editor').hidden) setIntervalEditor(true);
});
$('close-intervals').addEventListener('click', () => {
    setIntervalEditor(false);
    $('edit-bounds').focus();
});
$('cancel-intervals').addEventListener('click', cancelIntervals);
$('interval-editor').addEventListener('keydown', event => {
    if (event.key === 'Enter' && event.target.matches('input')) {
        event.preventDefault();
        $('apply-tool').click();
    }
});
$('add-interval').addEventListener('click', () => {
    if (pending.length >= maxIntervals) return;
    pending.push({bounds: [null, null]});
    renderIntervals();
    $('intervals').lastElementChild.querySelector('input').focus();
});
$('default-fit').addEventListener('click', () => {
    command(mode === 'scan' ? 'fit_scan' : 'fit_final', {
        degree: $('degree').valueAsNumber, edge: $('edge').valueAsNumber / 100, defaults: true
    });
});
function applyFit(degree) {
    const fit = mode === 'scan' ? fitStatus() : row().final.find(step => step.kind === 'fit');
    const draft = mode === 'final' ? finalFitPending : tool === 'fit' ? pending : [];
    if (!draft.every(complete)) {
        message('Complete the continuum intervals before fitting.', 'error');
        return;
    }
    const bounds = draft.map(interval => [...interval.bounds]);
    if (!bounds.length && mode === 'scan' && !fit) {
        message('Select continuum intervals before fitting this scan.', 'error');
        return;
    }
    const edge = tool === 'fit' ? $('edge').valueAsNumber / 100 : fit?.edge ?? row().scan_fit?.edge ?? 0.01;
    command(mode === 'scan' ? 'fit_scan' : 'fit_final', {degree, edge, bounds: bounds.length ? bounds : fit?.bounds});
}
$('apply-tool').addEventListener('click', () => {
    if (tool === 'fit') applyFit($('degree').valueAsNumber);
    else if (tool === 'edit') command(mode === 'scan' ? 'edit_scan' : 'edit_final',
        {bounds: pending.map(interval => [...interval.bounds])});
});
$('tsys-apply').addEventListener('click', () => {
    const input = $('tsys-limit');
    if (input.reportValidity() && input.value !== '') command('tsys_limit', {max_tsys_k: input.valueAsNumber});
});
$('tsys-auto').addEventListener('click', () => {
    $('tsys-limit').value = 0;
    command('tsys_limit', {max_tsys_k: 0});
});
$('apply-threshold').addEventListener('click', () => command('threshold_scan', {threshold}));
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
function tableAvailable() {
    return Object.hasOwn(state.available_tables, row().calibration_band);
}

function downloadNote(text, kind = '') {
    const note = $('calibration-download-note');
    note.textContent = text;
    note.dataset.kind = kind;
}

function openCalibrationDownload() {
    const dialog = $('calibration-download-dialog');
    if (dialog.open) return;
    downloadNote(`Download the calibration tables for ${pol}, BBC ${row().bbc} (${row().calibration_band}).`);
    dialog.showModal();
}

$('use-tables').addEventListener('click', () => {
    if (tableAvailable()) command('table_calibration');
    else if (row().calibration_band) openCalibrationDownload();
    else fetchCalibration();
});
$('menu-fetch-tables').addEventListener('click', fetchCalibration);
$('download-calibration-tables').addEventListener('click', fetchCalibration);
$('calibration-download-dialog').addEventListener('cancel', event => { if (busy) event.preventDefault(); });

async function fetchCalibration() {
    const item = activeEntry();
    if (busy || !item?.prepared) return;
    const dialog = $('calibration-download-dialog');
    const fromDialog = dialog.open;
    const buttons = dialog.querySelectorAll('button');
    const name = workspaceVisible ? (item.stage === 'Export' ? 'LHC' : item.stage) : pol;
    const apply = !workspaceVisible && mode === 'final' && Boolean(row().calibration_block);
    let result;
    let downloadError;
    if (fromDialog) {
        for (const button of buttons) button.disabled = true;
        downloadNote(`Downloading calibration tables for ${name}…`);
    }
    try {
        busy = true;
        ++requestNumber;
        paintControls();
        message(`Checking Desktop calibration tables for ${name}…`);
        try {
            await previewJob;
            result = await callEntry(item, 'calibration/fetch', {pol: name});
            entries.set(item.id, result.state);
            if (state?.id === item.id) rememberState(result.state);
        } catch (error) {
            downloadError = error.message;
            failed(error, item.id);
        } finally { busy = false; paintControls(); }
        if (!result) {
            if (!workspaceVisible && mode === 'scan') preview();
            return;
        }
        const origin = result.source === 'cached' ? 'Found cached' : 'Fetched';
        const found = `${origin} ${result.band} calibration tables.`;
        if (apply) {
            if (fromDialog) downloadNote(`Applying calibration to ${name}…`);
            if (await command('table_calibration')) message(`${found} Applied to ${name}.`);
            else downloadError = status.textContent;
        } else {
            if (!workspaceVisible && mode === 'scan') preview();
            message(found);
        }
    } finally {
        if (fromDialog) {
            for (const button of buttons) button.disabled = false;
            if (downloadError && state?.id === item.id && mode === 'final') downloadNote(downloadError, 'error');
            else dialog.close();
        }
    }
}
$('reset-reduction').addEventListener('click', async () => {
    const item = activeEntry();
    if (!item || busy) return;
    const dialog = $('reset-dialog');
    $('reset-name').textContent = item.filename;
    $('reset-policy').textContent = 'Next preparation will use ' + restPolicy.selectedOptions[0].text + '.';
    dialog.returnValue = 'cancel';
    dialog.showModal();
    await new Promise(resolve => dialog.addEventListener('close', resolve, {once: true}));
    if (dialog.returnValue !== 'reset') return;
    busy = true;
    ++requestNumber;
    paintControls();
    try {
        const {entry} = await callEntry(item, 'reset');
        clearReduction(entry.id);
        entries.set(entry.id, entry);
        selectedEntry = entry.id;
        message('Reduction reset. Start again with the uploaded RAW.');
    } catch (error) {
        failed(error, item.id);
    } finally {
        busy = false;
        paintControls();
    }
});

function clearCalibrationView(id) {
    for (const graph of [finalPlot, epochPlot, combinedPlot]) {
        for (const key of graph.vertical.keys()) if (key.startsWith(id + '/')) graph.vertical.delete(key);
    }
    if (state?.id === id) {
        setProduct(null);
        $('exported-name').value = '';
        clearPlots();
    }
}

$('disable-all').addEventListener('click', async () => {
    if (busy) return;
    busy = true;
    ++requestNumber;
    paintControls();
    try {
        const result = await json(`${review}/disable-calibration`, {method: 'POST', headers});
        const current = new Set(result.entries.map(item => item.id));
        for (const id of entries.keys()) if (!current.has(id)) forgetEntry(id);
        for (const item of result.entries) {
            const old = entries.get(item.id);
            if (old?.revision > item.revision) continue;
            if (item.revision !== old?.revision) {
                clearCalibrationView(item.id);
                if (state?.id === item.id) state = undefined;
            }
            entries.set(item.id, item);
            if (isStarting(item)) watchStart(item.id);
        }
        selectedEntry ??= entries.keys().next().value;
        message(result.entries.some(item => item.needs_finalization)
            ? 'Calibration off for all observations. Finalize previously calibrated results again.'
            : 'Calibration off for all observations.');
    } catch (error) {
        message(error.message, 'error');
    } finally {
        busy = false;
        paintControls();
    }
});

$('disable-tables').addEventListener('change', async event => {
    const enabled = !event.target.checked;
    const item = activeEntry();
    if (!item) { defaultCalibration = enabled; return; }
    busy = true;
    ++requestNumber;
    paintControls();
    try {
        const reply = await callEntry(item, 'command', {action: 'automatic_calibration', enabled});
        if (reply.entry) {
            entries.set(item.id, reply.entry);
        } else {
            clearCalibrationView(item.id);
            if (state?.id === item.id) rememberState(reply.state);
            else rememberOutline(reply.state);
        }
        message(enabled ? 'Calibration enabled.' : reply.state?.needs_finalization
            ? 'Calibration off. Confirm the summaries again before downloading FITS.' : 'Calibration off.');
    } catch (error) {
        failed(error, item.id);
    } finally {
        busy = false;
        paintControls();
    }
    if (!workspaceVisible && state?.id === item.id) {
        if (mode === 'combined' && state.stage !== 'Export') navigate(state.stage, 'final');
        else if (mode === 'final' && row().calibration_block) await command('summary');
        else preview();
    }
});
$('menu-tables').addEventListener('click', () => {
    $('tables-error').textContent = '';
    $('tables-dialog').showModal();
});
$('tables-form').addEventListener('submit', async event => {
    event.preventDefault();
    if (busy) return;
    const item = activeEntry();
    const data = new FormData(event.currentTarget);
    data.set('revision', item.revision);
    const submit = event.submitter;
    busy = true;
    ++requestNumber;
    submit.disabled = true;
    let apply = false;
    try {
        const reply = await json(`${review}/${item.id}/calibration`, {method: 'POST', headers, body: data});
        entries.set(item.id, reply.state);
        if (state?.id === item.id) rememberState(reply.state);
        $('tables-dialog').close();
        $('tables-form').reset();
        apply = !workspaceVisible && mode === 'final' && row().calibration_block && tableAvailable();
        message('Calibration tables loaded.');
    } catch (error) {
        if (error.result?.state || error.result?.kind === 'gone') failed(error, item.id);
        else $('tables-error').textContent = error.message;
    } finally {
        busy = false;
        submit.disabled = false;
        paintControls();
    }
    if (apply) await command('table_calibration');
    else preview();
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
        const response = await fetch(`${review}/${state.id}/scans`, {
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
    const item = activeEntry();
    if (!item?.prepared) return;
    const details = restDetails(item);
    const fields = [['Source', item.source], ['Archive', item.filename], ['Date (UTC)', item.utc], ['MJD', item.mjd],
        ['Observing mode', observingLabel(item)], ['Pairs', item.pair_count],
        ...details.fields, ...details.warnings.map(issue => ['Warning', issue]),
        ...item.bbcs.map(bbc => [`BBC ${bbc.slot}`, `${bbc.rest_mhz} MHz · ${bbc.velocity_kms} km/s`])];
    $('properties-data').replaceChildren(...fields.flatMap(([label, value]) => {
        const dt = document.createElement('dt'), dd = document.createElement('dd');
        dt.textContent = label; dd.textContent = value; return [dt, dd];
    }));
    $('properties-dialog').showModal();
}
$('rest-warning').addEventListener('click', showProperties);
$('properties').addEventListener('click', showProperties);
$('menu-properties').addEventListener('click', showProperties);
document.addEventListener('viewer-theme', () => {
    for (const item of plots) item.draw();
});
for (const menu of document.querySelectorAll('.menubar details')) menu.addEventListener('click', event => {
    if (event.target.closest('button')) menu.open = false;
});
document.addEventListener('click', event => {
    for (const menu of document.querySelectorAll('.menubar details[open]')) if (!menu.contains(event.target)) menu.open = false;
});

// Keep the exact revision and reference checked by the user. An expired
// selection must never shrink or switch to a newer reduction on its own.
function currentProduct(item, now) {
    const ref = products.get(item.id);
    return item.completed && ref?.revision === item.revision && ref.expires > now ? ref : null;
}

function paintSelection() {
    if (!selectionTools) return;
    clearTimeout(selectionTimer);
    const now = performance.now();
    let nextExpiry = Infinity;
    const locked = busy || checkingProducts;
    for (const input of $('archive-rows').querySelectorAll('input[type=checkbox]')) {
        const item = entries.get(input.value);
        if (!item) continue;
        const ref = currentProduct(item, now);
        if (ref) nextExpiry = Math.min(nextExpiry, ref.expires);
        input.disabled = locked || (!archiveProduct && !ref);
        input.checked = chosen.has(item.id);
        input.title = archiveProduct ? 'Select observation for viewer or archive review' : ref ? 'Select for RT4SV++ Online' : item.completed
            ? 'A current FITS is required. Revisit Final spectra or renew an expired link with Download FITS.'
            : 'Finish the reduction to select it.';
    }
    if (Number.isFinite(nextExpiry)) selectionTimer = setTimeout(paintSelection, nextExpiry - now + 1);
    const blocked = [...chosen.values()].find(ref => {
        const item = entries.get(ref.id);
        return !item || !ref.value || currentProduct(item, now)?.value !== ref.value;
    });
    $('selected-count').textContent = `${chosen.size} selected`;
    $('open-selected').disabled = locked || !chosen.size || Boolean(blocked);
    $('select-completed').disabled = locked || !entries.size;
    $('clear-selected').disabled = locked || !chosen.size;
    const note = $('selection-note');
    if (archiveProduct) {
        const selected = transferSelection(false);
        const all = transferSelection(true);
        for (const [button, selection] of [[$('archive-selected'), selected], [$('archive-reduced'), all]]) {
            button.disabled = locked || !selection.ready.length;
            button.title = selection.ready.length ? 'Review finalized FITS in Archive before importing.'
                : 'No eligible FITS. Select a completed reduction or renew its link with Download FITS.';
        }
        note.hidden = !blocked;
        note.textContent = blocked ? selected.summary + ' The viewer requires all selected FITS to be current.' : '';
        return;
    }
    note.hidden = !blocked;
    note.textContent = blocked
        ? `${blocked.filename} changed or expired. Clear the selection or select all completed again.` : '';
}

async function refreshProducts(selectAll = false) {
    if (!selectionTools) return;
    const requestId = ++productRequest;
    checkingProducts = true;
    paintSelection();
    try {
        // Final spectra may still be saving the product when the user returns.
        await previewJob;
        const start = performance.now();
        const result = await json(`${review}/products`, {headers});
        if (requestId !== productRequest) return;
        products.clear();
        for (const {entry, token, remaining_ms} of result.products) {
            const {id, revision, filename} = entry;
            if (entries.get(id)?.revision > revision) continue;
            const local = entries.get(id);
            if (!local || !reducing(local) || local.revision < revision) entries.set(id, entry);
            products.set(id, {id, revision, filename, expires: start + remaining_ms, value: `${id}:${revision}:${token}`});
        }
        if (selectAll) {
            chosen.clear();
            const now = performance.now();
            for (const item of entries.values()) {
                const ref = currentProduct(item, now);
                if (ref) chosen.set(item.id, ref);
            }
            message(chosen.size ? '' : 'No completed observations have a current FITS reference.');
        }
    } catch (error) {
        if (requestId !== productRequest) return;
        products.clear();
        message(error.message, 'error');
    } finally {
        if (requestId === productRequest) {
            checkingProducts = false;
            if (workspaceVisible) paintArchive();
        }
    }
}

if (selectionTools) {
    selectionTools.hidden = false;
    $('archive-rows').addEventListener('change', event => {
        const input = event.target;
        if (input.type !== 'checkbox') return;
        if (input.checked) {
            const item = entries.get(input.value);
            chosen.set(item.id, currentProduct(item, performance.now()) || {id: item.id, filename: item.filename});
        }
        else chosen.delete(input.value);
        paintSelection();
    });
    $('select-completed').addEventListener('click', () => refreshProducts(true));
    $('clear-selected').addEventListener('click', () => {
        chosen.clear();
        paintSelection();
    });
    $('open-selected').addEventListener('click', () => {
        if (busy || !chosen.size) return;
        const body = new URLSearchParams();
        for (const ref of chosen.values()) body.append('selection', ref.value);
        openInViewer(`${review}/viewer`, body, true);
    });
}

function paintArchiveProduct() {
    if (!archiveProduct) return;
    archiveProduct.disabled = busy || !product;
    archiveProduct.title = product ? 'Review this finalized FITS in Archive before importing.'
        : 'Finish the reduction or renew its link with Download FITS.';
}

function transferSelection(all) {
    const now = performance.now();
    const selection = all ? [...entries.values()].filter(item => item.completed) : [...chosen.values()];
    const ready = [];
    let unfinished = 0;
    for (const selected of selection) {
        const item = entries.get(selected.id);
        const ref = item && currentProduct(item, now);
        if (ref && (all || ref.value === selected.value)) ready.push(ref.value);
        else if (item && !item.completed && !selected.value && item.automatic?.status !== 'failed' &&
                item.job?.status !== 'failed') unfinished++;
    }
    const failed = selection.length - ready.length - unfinished;
    const summary = `Total selected ${selection.length} · Ready for transfer ${ready.length} · ` +
        `Not yet reduced ${unfinished} · Failed or unavailable ${failed}.`;
    return {ready, summary, partial: Boolean(unfinished || failed)};
}

function transferChoice(title, note, append) {
    const dialog = $('archive-transfer-dialog');
    $('archive-transfer-title').textContent = title;
    $('archive-transfer-note').textContent = note;
    $('archive-replace').hidden = !append;
    $('archive-continue').textContent = append ? 'Append to batch' : 'Continue with ready observations';
    dialog.returnValue = '';
    dialog.showModal();
    return new Promise(resolve => dialog.addEventListener('close', () => resolve(dialog.returnValue), {once: true}));
}

async function transferToArchive({ready, summary, partial}) {
    if (busy || !ready.length) return;
    busy = true;
    paintControls();
    try {
        if (partial && await transferChoice('Review selection', summary, false) !== 'continue') return;
        const body = new URLSearchParams({csrf: window.frameElement.archiveCredentials(), action: 'new', generation: ''});
        for (const value of ready) body.append('selection', value);
        const stage = () => json(`${review}/archive`, {method: 'POST', headers, body});
        message('Staging finalized FITS for archive review…');
        let result = await stage();
        if (result.pending) {
            const choice = await transferChoice('Pending archive import',
                `The previous batch contains ${result.observations} observations and ${result.lists} flag lists. ` +
                'Append and review together, discard that batch and stage only this transfer, or cancel.', true);
            if (!['continue', 'replace'].includes(choice)) {
                message('Transfer cancelled. The previous batch is unchanged.');
                return;
            }
            body.set('generation', result.pending);
            body.set('action', choice === 'replace' ? 'replace' : 'append');
            result = await stage();
        }
        if (!result.batch) throw new Error('No products staged. Check your archive session.');
        message('');
        window.frameElement.dispatchEvent(new CustomEvent('products-staged', {detail: result.batch}));
    } catch (error) {
        if (['unavailable', 'stale'].includes(error.result?.kind)) {
            if (workspaceVisible) await refreshProducts();
            else setProduct(null);
        }
        message(error.message, 'error');
    } finally { busy = false; paintControls(); }
}

if (archiveProduct) {
    archiveProduct.onclick = () => {
        if (product) transferToArchive({ready: [`${product.id}:${product.revision}:${product.token}`]});
    };
    $('archive-selected').onclick = () => transferToArchive(transferSelection(false));
    $('archive-reduced').onclick = () => transferToArchive(transferSelection(true));
}

if (window.frameElement?.viewerCredentials) {
    window.frameElement.restoreProduct = async (body, valid) => {
        if (busy || document.querySelector('dialog[open]')) {
            throw new Error('Finish the current SSDDR action first.');
        }
        busy = true;
        ++requestNumber;
        paintControls();
        let combined;
        try {
            await previewJob;
            const result = await json(`${review}/source`, {method: 'POST', headers, body}, valid);
            if (!valid()) return false;
            // Do not run prepareProduct here. A return must never export or renew a product.
            combined = await callEntry(result.state, 'preview', {view: 'combined'}, valid);
            if (!valid()) return false;
            if (!combined.product?.remaining_ms || combined.product.token !== result.product.token) {
                throw new Error('Source FITS changed or expired.');
            }
            if (state && !workspaceVisible) Object.assign(viewMemory(), {pol, mode});
            clearPlots();
            scanCache.clear();
            stackCache.clear();
            rememberState(combined.state);
            selectedEntry = state.id;
            $('exported-name').value = result.filename;
            setProduct(combined.product);
            message('');
        } finally {
            busy = false;
            paintControls();
        }
        navigate('Export', 'combined', false, combined.plots);
        return true;
    };
}

async function prepareProduct(result, valid) {
    if (!openViewer || !window.frameElement?.viewerCredentials) return;
    // Use the ordinary SSDDR export once. Visiting final spectra again must
    // not silently renew an expired download reference.
    if (result.state.completed && !result.state.export_current) {
        result = await call('export', {}, valid);
    }
    if (!valid() || !result) return;
    rememberState(result.state);
    setProduct(result.product);
    if (result.filename) $('exported-name').value = result.filename;
}

function setProduct(reference) {
    if (!openViewer) return;
    clearTimeout(expiryTimer);
    product = null;
    openViewer.hidden = true;
    paintArchiveProduct();
    if (!reference?.remaining_ms || !state?.completed || !window.frameElement?.viewerCredentials) return;
    product = {id: state.id, revision: state.revision, token: reference.token};
    openViewer.hidden = false;
    paintArchiveProduct();
    expiryTimer = setTimeout(() => setProduct(null), reference.remaining_ms);
}

openViewer?.addEventListener('click', () => {
    if (busy || !product) return;
    openInViewer(`${review}/${product.id}/viewer`, new URLSearchParams({
        product: product.token, reduction_revision: product.revision,
    }));
});

async function openInViewer(url, body, bulk = false) {
    busy = true;
    paintControls();
    message(bulk ? 'Opening selected FITS in RT4SV++ Online…' : 'Opening the finalized FITS in RT4SV++ Online…');
    try {
        const {csrf, revision} = window.frameElement.viewerCredentials();
        body.set('csrf', csrf);
        body.set('revision', revision);
        const result = await json(url, {method: 'POST', headers, body});
        if (!result?.opened) throw new Error('The viewer could not open this FITS.');
        message('');
        window.frameElement.dispatchEvent(new Event('product-opened'));
    } catch (error) {
        if (['unavailable', 'stale'].includes(error.result?.kind)) {
            if (bulk) await refreshProducts();
            else setProduct(null);
        }
        message(error.message, 'error');
    } finally { busy = false; paintControls(); }
}

function downloadFile(url, filename) {
    const anchor = document.createElement('a');
    anchor.href = url;
    anchor.download = filename;
    anchor.click();
}

async function downloadFits() {
    const item = activeEntry();
    if (busy || !item?.completed) return;
    busy = true;
    ++requestNumber;
    paintControls();
    message('Writing FITS…');
    try {
        await previewJob;
        const result = await callEntry(item, 'export');
        entries.set(item.id, result.state);
        if (state?.id === item.id) {
            rememberState(result.state);
            setProduct(result.product);
            $('exported-name').value = result.filename;
        }
        downloadFile(result.download, result.filename);
        message('FITS download started.');
        if (workspaceVisible) refreshProducts();
    } catch (error) {
        failed(error, item.id);
    } finally { busy = false; paintControls(); }
}
$('menu-export').addEventListener('click', downloadFits);
$('download').addEventListener('click', downloadFits);

function confirmPartialCollection(total, ready) {
    const dialog = $('fits-collection-dialog');
    const skipped = total - ready;
    const files = `${ready} FITS ${ready === 1 ? 'file' : 'files'}`;
    $('fits-collection-note').textContent = `${ready} of ${total} observations are ready. The ZIP will contain ${files}. ` +
        `The ${skipped} unfinished ${skipped === 1 ? 'observation' : 'observations'} will be skipped.`;
    $('confirm-fits-collection').textContent = `Download ${files}`;
    dialog.returnValue = '';
    dialog.showModal();
    return new Promise(resolve => dialog.addEventListener('close', () => resolve(dialog.returnValue === 'download'), {once: true}));
}

$('download-all').addEventListener('click', async () => {
    if (busy) return;
    busy = true;
    paintControls();
    message('Checking which observations are ready…');
    try {
        const collection = await json(`${review}/fits.zip`, {headers});
        const count = collection.ready.length;
        if (!count) {
            message('No observations are ready to export.');
            return;
        }
        if (count < collection.total) {
            message('');
            if (!await confirmPartialCollection(collection.total, count)) return;
        }
        message('Writing FITS collection…');
        const response = await fetch(`${review}/fits.zip`, {
            method: 'POST', headers: {...headers, 'Content-Type': 'application/json'}, body: JSON.stringify(collection),
        });
        if (!response.ok) throw new Error((await response.json()).error || 'Could not download FITS.');
        const url = URL.createObjectURL(await response.blob());
        downloadFile(url, 'ssddr-fits.zip');
        setTimeout(() => URL.revokeObjectURL(url), 1000);
        message('FITS collection download started.');
        refreshProducts();
    } catch (error) {
        message(error.message, 'error');
    } finally { busy = false; paintControls(); }
});
document.addEventListener('keydown', event => {
    if (event.key === 'Escape' && intervalSnapshot && !workspaceVisible && !event.target.closest('dialog')) {
        event.preventDefault();
        cancelIntervals();
        return;
    }
    if (workspaceVisible || busy || event.ctrlKey || event.altKey || event.metaKey ||
            event.target.closest('input, select, textarea, dialog, [contenteditable="true"]')) return;
    const key = event.key.toLowerCase();
    if (key === 'arrowleft' && mode === 'scan') advancePair(-1);
    else if (key === 'arrowright' && mode === 'scan') advancePair(1);
    else if (key === 'k' && mode === 'scan') $('accept').click();
    else if (key === 'd' && mode === 'scan') $('discard').click();
    else if (key === 'n' && mode === 'scan') $('summary-tab').click();
    else if (key === 'n' && mode === 'final') $('confirm').click();
    else if (key === 'p') backToWorkspace();
    else if (mode !== 'combined' && /^[1-9t]$/.test(key)) applyFit(key === 't' ? 10 : Number(key));
    else if (key === 'i' && mode !== 'combined') changeTool(mode === 'scan' ? 'threshold' : 'pan');
    else if (key === 'a' && mode === 'scan' && tool === 'threshold') $('apply-threshold').click();
    else if (mode !== 'combined' && ['f', 'r', 'z'].includes(key)) changeTool({f: 'fit', r: 'edit', z: 'pan'}[key]);
    else if (key === 'enter' && mode !== 'combined' && !event.target.closest('button, summary')) $('apply-tool').click();
    else if (key === 'b') $('reset-view').click();
    else if (key === 'escape') changeTool(tool);
    else return;
    event.preventDefault();
});
const automatic = automation({
    entries, review, headers, json, selected: () => entries.get(selectedEntry),
    error: text => message(text, 'error'), clear: clearReduction,
    refresh: done => {
        if (workspaceVisible) paintArchive();
        // Make completed members available while later reductions are still queued.
        if (done || (archiveProduct && !checkingProducts && [...entries.values()].some(item =>
                item.automatic?.status === 'completed' && item.export_current &&
                products.get(item.id)?.revision !== item.revision))) refreshProducts();
    },
});
$('show-proposals').onclick = () => inspect(state, pol, pair, mode);
paintControls();
automatic.poll();
if (selectionTools) refreshProducts();
for (const item of entries.values()) if (isStarting(item)) watchStart(item.id);

// Keep the active field visible within its own scrollport on a DPI or layout change.
const sidebarTools = document.querySelector('.sidebar-tools');
new ResizeObserver(() => {
    const field = document.activeElement;
    if (!intervalSnapshot || !sidebarTools.contains(field)) return;
    const rect = field.getBoundingClientRect(), port = sidebarTools.getBoundingClientRect();
    if (rect.bottom > port.bottom) sidebarTools.scrollTop += rect.bottom - port.bottom;
    else if (rect.top < port.top) sidebarTools.scrollTop -= port.top - rect.top;
}).observe(sidebarTools);

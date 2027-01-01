/** Automatic batch controls share the observation list and ordinary review state. */
const $ = id => document.getElementById(id);
export const reducing = item => ['queued', 'running'].includes(item?.automatic?.status);

export function automation({entries, review, headers, json, refresh, error, selected, clear}) {
    const url = review + '/automation';
    const dialog = $('auto-dialog');
    const form = $('auto-form');
    let batch, timer, submitting = false, generation = 0, candidates = [], targets = [];

    function paint(busy, starting) {
        const locked = busy || submitting || (batch && !batch.done) || [...entries.values()].some(reducing);
        $('auto-selected').disabled = Boolean(locked || !selected() || starting);
        $('reduce-all').disabled = Boolean(locked || !entries.size);
    }

    function summary() {
        const replace = $('auto-replace').checked;
        $('auto-rest').textContent = 'New observations use ' + $('rest-policy').selectedOptions[0].text +
            '. Prepared observations keep their REST settings.';
        targets = candidates.filter(item => !item.prepared || replace);
        const overrides = targets.filter(item => item.mode_override || item.observing_mode !== 'auto').length;
        $('auto-counts').textContent = targets.length + ' to process · ' + (entries.size - targets.length) + ' skipped';
        $('auto-submit').disabled = !targets.length || submitting;
        const onlyExisting = !targets.some(item => !item.prepared);
        for (const pol of ['LHC', 'RHC']) {
            const field = $('auto-' + pol);
            field.disabled = onlyExisting;
            field.closest('label').hidden = onlyExisting && candidates.length > 1;
            if (onlyExisting && candidates.length === 1) field.value = candidates[0].selected_bbc[pol];
        }
        $('auto-bbc-note').hidden = !targets.some(item => item.prepared);
        $('auto-policy').querySelector('[value=retain]').disabled = !onlyExisting;
        if (!onlyExisting && $('auto-policy').value === 'retain') $('auto-policy').value = 'inherit';
        const policy = $('auto-policy').value;
        const enabled = policy === 'inherit' ? targets.filter(item => item.automatic_calibration).length
            : policy === 'none' ? 0 : targets.length;
        $('auto-modes').textContent = overrides + ' keep their observation mode · Calibration requested for ' + enabled + ' of ' + targets.length;
    }

    function confirmBatch(all) {
        form.reset();
        candidates = (all ? [...entries.values()] : [selected()])
            .filter(item => item && !['queued', 'preparing'].includes(item.job?.status));
        $('auto-title').textContent = all ? 'Reduce all' : 'Auto reduce selected · ' + selected().filename;
        $('auto-error').textContent = '';
        $('replace-option').hidden = !candidates.some(item => item.prepared);
        summary();
        dialog.showModal();
    }

    function display(next) {
        const firstUpdate = batch?.id !== next?.id;
        batch = next;
        if (!batch) {
            $('batch-panel').hidden = true;
            refresh(false);
            return;
        }
        let changed = false;
        for (const update of batch.updates) {
            const old = entries.get(update.id);
            if (!old || !update.entry || old.revision > update.entry.revision) continue;
            if (old.revision < update.entry.revision) clear(update.id);
            entries.set(update.id, update.entry);
            changed = true;
        }
        for (const item of entries.values()) {
            if (reducing(item) && item.id === batch.current_id && item.automatic.status !== 'running') {
                item.automatic.status = 'running';
                changed = true;
            }
        }
        $('batch-panel').hidden = false;
        $('batch-counts').textContent = `Total ${batch.total} · Successful ${batch.completed - batch.review} · ` +
            `With warnings ${batch.review} · Failed ${batch.failed} · Cancelled ${batch.cancelled} · Skipped ${batch.skipped}`;
        const outcome = batch.cancelled ? 'Stopped' : batch.failed || batch.review ? 'Review required' : 'Complete';
        $('batch-current').textContent = batch.done ? outcome : batch.cancelling ? 'Cancelling…'
            : [batch.current, batch.stage].filter(Boolean).join(' · ');
        $('batch-progress').max = batch.total;
        $('batch-progress').value = batch.cursor;
        $('cancel-batch').hidden = batch.done;
        $('cancel-batch').disabled = batch.cancelling;
        $('dismiss-batch').hidden = !batch.done;
        if (changed || batch.done || firstUpdate) refresh(batch.done);
        if (!batch.done) timer = setTimeout(poll, 450);
    }

    async function poll() {
        const ticket = ++generation;
        clearTimeout(timer);
        const query = batch ? '?' + new URLSearchParams({id: batch.id, since: batch.cursor}) : '';
        try {
            const result = await json(url + query, {headers});
            if (ticket === generation) display(result.batch);
        } catch (problem) {
            if (ticket !== generation) return;
            error('Cannot refresh automatic progress. Retrying…');
            timer = setTimeout(poll, 2500);
        }
    }

    async function submit(method, body) {
        if (submitting) return;
        submitting = true;
        clearTimeout(timer);
        ++generation;
        $('auto-submit').disabled = $('cancel-batch').disabled = true;
        try {
            const result = await json(url, {method, headers: {...headers, 'Content-Type': 'application/json'},
                body: JSON.stringify(body)});
            if (method === 'POST') {
                for (const item of targets) item.automatic = {status: 'queued'};
                dialog.close();
            }
            display(result.batch);
        } catch (problem) {
            if (dialog.open) $('auto-error').textContent = problem.message;
            else error(problem.message);
            poll();
        } finally {
            submitting = false;
            if (dialog.open) summary();
            refresh(false);
        }
    }

    $('auto-selected').onclick = () => confirmBatch(false);
    $('reduce-all').onclick = () => confirmBatch(true);
    $('auto-replace').onchange = summary;
    $('auto-policy').onchange = summary;
    $('cancel-batch').onclick = () => submit('DELETE', {id: batch.id});
    $('dismiss-batch').onclick = () => { $('batch-panel').hidden = true; };
    form.onsubmit = event => {
        event.preventDefault();
        const settings = {calibration: $('auto-policy').value, repair_rfi: $('auto-repair').checked,
            allow_mismatch: $('auto-mismatch').checked};
        for (const input of form.querySelectorAll('input[type=number]')) settings[input.name] = input.valueAsNumber;
        settings.edge_fraction = Number((settings.edge / 100).toFixed(5));
        delete settings.edge;
        // getRandomValues is also available on the pilot's HTTP LAN origin.
        const id = crypto.getRandomValues(new Uint32Array(4)).join('-');
        submit('POST', {id, rest_policy: $('rest-policy').value, mode: $('auto-mode').value,
            entries: targets.map(item => ({id: item.id, revision: item.revision})),
            bbcs: ['LHC', 'RHC'].map(pol => Number($('auto-' + pol).value)), settings, replace: $('auto-replace').checked});
    };
    return {paint, poll};
}

export function inspect(state, pol, pair, mode) {
    const info = $('proposal-info');
    const {model, settings} = state.automation;
    const ranges = values => values?.map(([a, b]) => a === b ? a : a + '–' + b).join(', ') || 'None';
    const text = (tag, value) => {
        const node = document.createElement(tag);
        node.textContent = value;
        return node;
    };
    const field = (list, key, value) => list.append(text('dt', key), text('dd', value));
    info.replaceChildren(text('p', 'Factory ' + model.version + ' · ' + model.runtime),
        text('p', 'Original labels and fit support use one-based inclusive channels. Manual edits take precedence.'));
    for (const name of mode === 'combined' ? ['LHC', 'RHC'] : [pol]) {
        const row = state.polarizations[name];
        if (!row.proposals) continue;
        const scan = mode === 'scan';
        const index = state.pairs.findIndex(item => item.id === pair);
        const original = scan ? row.proposals.scans[index] : row.proposals.final;
        const list = document.createElement('dl');
        info.append(text('h3', name + ' · BBC ' + row.bbc + (scan ? ' · Scan ' + (index + 1) : ' · Final spectrum')), list);
        field(list, 'Original stack', row.proposals.accepted.join(', '));
        field(list, 'Current stack', row.order.map(id => state.pairs.find(item => item.id === id).number).join(', ') || 'Empty');
        if (scan) {
            field(list, 'Proposed', original.proposed ? 'Accept' : 'Reject');
            field(list, 'Current', row.decisions[pair]?.status || 'Undecided');
        }
        if (original.reason || original.fallback) field(list, 'Decision note', original.fallback || original.reason);
        if (original.labels) {
            const strip = document.createElement('div');
            strip.className = 'annotation-strip';
            const runs = Object.entries(original.labels).flatMap(([label, intervals]) =>
                intervals.map(([first, last]) => ({label, first, last})));
            for (const {label, first, last} of runs.sort((a, b) => a.first - b.first)) {
                const span = document.createElement('span');
                span.dataset.label = label;
                span.style.flexGrow = last - first + 1;
                span.title = label + ' · ' + first + '–' + last;
                strip.append(span);
            }
            list.append(strip);
            for (const [label, values] of Object.entries(original.labels)) {
                field(list, label, ranges(values));
                list.lastElementChild.previousElementSibling.dataset.label = label;
            }
            field(list, 'Proposed fit', 'Order ' + original.order + ' · ' + ranges(original.continuum));
            field(list, 'Proposed repair', ranges(original.rfi));
            field(list, 'Original fit support', ranges(original.support));
        }
        const fit = scan ? row.decisions[pair]?.fit : row.final.find(step => step.kind === 'fit');
        const units = scan ? 'channels' : 'km/s';
        field(list, 'Current fit', fit ? 'Order ' + fit.degree + ' · ' + fit.edge * 100 + '% per edge · ' +
            (fit.bounds ? ranges(fit.bounds) + ' ' + units : 'Default bounds') : 'None');
        const edits = scan ? row.decisions[pair]?.edits : row.final.filter(step => step.kind === 'edit').map(step => step.bounds);
        field(list, 'Current repairs', edits?.length ? edits.map(ranges).join(' / ') + ' ' + units : 'None');
        const originalCalibration = row.proposals.calibration;
        field(list, 'Original calibration', originalCalibration.factor === null ? 'K' :
            originalCalibration.factor + ' Jy/K · ' + originalCalibration.method);
        field(list, 'Current calibration', row.factor === null ? 'K' : row.factor + ' Jy/K · ' + (row.table || 'Manual'));
        if (row.table_details) {
            const table = row.table_details;
            field(list, 'Source epochs (MJD)', table.epochs.join(' · '));
            field(list, 'Coverage (MJD)', table.coverage.join('–'));
            field(list, 'Table SHA-256', table.checksum);
            field(list, 'Generation', table.generation);
        }
    }
    const identity = document.createElement('dl');
    field(identity, 'Calibration policy', settings.calibration);
    field(identity, 'Scan / final order', settings.scan_order + ' / ' + settings.final_order);
    field(identity, 'Excluded per edge', settings.edge_fraction * 100 + '%');
    field(identity, 'Minimum fraction / span', settings.min_continuum_fraction + ' / ' + settings.min_continuum_span);
    field(identity, 'Minimum spectral span', settings.min_span_k + ' K');
    field(identity, 'Maximum Tsys', settings.max_tsys_k ? settings.max_tsys_k + ' K' : 'Automatic by transition');
    field(identity, 'Repair RFI', settings.repair_rfi ? 'Yes' : 'No');
    field(identity, 'Spectra per batch', settings.batch_size);
    for (const key of ['manifest', 'scan', 'final']) field(identity, key + ' SHA-256', model[key]);
    info.append(text('h3', 'Model provenance'), identity);
    $('proposals').showModal();
}

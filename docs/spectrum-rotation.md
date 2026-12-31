# Rotate a spectrum

1. Open a reduced FITS dataset. Select a cell in **Dynamic Spectrum** or use **Choose observation**. Open **Rotate**. The initial target is one active epoch.
2. Enter a whole number of channels (default 1). **Rotate +** moves features to lower channel numbers, **Rotate −** to higher ones. Samples wrap at the ends. One click edits the session and updates the linked previews. The header counts unsaved observations.
3. Leave **Rotate L/RHC together** checked to shift both hands. Clear it to edit the displayed polarization alone. For several observations check **Epoch range** and choose inclusive, one-based endpoints. Each row wraps at its own length. Flags determine the active list. Changing zoom or analysis bounds leaves edit targets alone.
4. **Undo last** reverses the most recent unsaved operation across its targets. **Restore original** returns the chosen epochs to the state at opening or their last successful session save. A page refresh in the same workspace retains the edits. Save or restore an edited epoch before excluding it.
5. **Download FITS** exports edited or session-saved rows in the selected range. A single observation downloads as FITS. Several download in a ZIP numbered by active epoch. Export leaves the working samples and undo history intact.
6. **Save in session** confirms the number of edited files, verifies each masked product and replaces the session baselines for just those rows. This removes their unsaved history. **Download the copies before closing**. Closing, replacing or expiring a workspace loses its private products. No local input or live archive file is overwritten.

## Science and limits

A positive count k reads source (i + k) modulo N at output channel i. The velocity grid, rest frequencies, BBC settings and units stay fixed. A native sample remains editable when shifted to an edge. A gap between observations or outside a row's velocity coverage has no channel to rotate. Missing native samples prevent rotation. The FITS reader rejects nonfinite inputs.

For independent LHC or RHC movement the viewer derives I = (LHC + RHC)/2 and V = (RHC − LHC)/2. An independent I or V edit freezes both Stokes rows. Moving a hand leaves them frozen. Moving the pair shifts all four rows. **Recalculate I/V** discards the independent edits in that range and unlocks FITS writing. The two stored hands are never reconstructed from I and V.

Moving the initial padding also moves its deterministic noise mask. Actual zero measurements retain their usual uncertainty. The viewer recomputes noise for the changed rows. A new revision clears collected curves, comparisons, period searches and previous diagnostics. Run those analyses again on the current revision. Analysis bounds and the active velocity remain in place.

Only final FITS generation applies the reader's 24-channel mask at each end again. Physical edge cells are preserved byte-for-byte for ordinary unscaled FITS columns. The writer patches the two interior columns in disk order, updates an existing checksum and verifies the physical values and all decoded arrays. A write or verification failure leaves the workspace revision intact.

## Operations

User files share one private temporary backing file per dataset for the original FITS templates. Allow space for the uncompressed inputs, staging and downloads. Archive products use digest-checked members. If an archive member changed, reopen the dataset before generating a product from the new version.

Public archive rotation writes return HTTP 403 even with upload and replacement enabled. There is no public authorization switch for this operation. Until [RT4-065](https://github.com/dachshund-ncu/rt4-docs/issues/65), the private test adapter is exercised only on disposable copies. A trusted reviewer sees the exact revision, count, paths, input hashes and net channel offsets per hand. The [replacement transaction](archive-replacement-a3-report.md) retains the prior FITS, records hashes, observation identities, reviewer, UTC and outcome, and publishes one index generation. Existing viewers keep their own revision. Reopen to read a newly published version. Future authorization must check data_admin or archive_admin on the server.

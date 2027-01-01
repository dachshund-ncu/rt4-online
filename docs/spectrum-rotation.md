# Rotate a spectrum

1. Open a reduced FITS dataset. Select a cell in **Dynamic Spectrum** or use **Choose observation**. Open **Rotate**. The initial target is one active epoch.
2. Enter a whole number of channels (default 1). **Rotate +** moves features to lower channel numbers, **Rotate −** to higher ones. Samples wrap at the ends. For example, +3 moves channel 100 to 97 even on a reversed velocity axis. One click edits the session and updates the linked previews. The header counts unsaved observations.
3. Leave **Rotate L/RHC together** checked to shift both hands. Clear it to edit the displayed polarization alone. For several observations check **Epoch range** and choose inclusive, one-based endpoints. Each row wraps at its own length. Flags determine the active list. Changing zoom or analysis bounds leaves edit targets alone.
4. **Undo rotation** reverses the last unsaved step of the **active epoch**, even when a range is selected. Check the epoch, last signed shift and polarization above the map. Hover over the button for the filename. A group shift adds one step to each affected observation. Undo on B leaves A and C in place. Shifting both hands together is one step. Repeat to reach that epoch’s baseline. Changing the tool settings or switching epochs leaves the history intact.
5. **Undo all rotations** asks for confirmation and counts each observation with unsaved rotations once, including those outside the selected range or visible map. Cancel keeps the samples, history and selection intact. Confirm to restore each observation to its own baseline. Session saves, flags, selection and display settings are preserved. A refresh in the same live workspace retains history. Save or undo an observation’s rotations before excluding it.

   - **Local files** follow the same rule as Desktop. Undo covers the **entire loaded dataset** in this session, whether FITS OBJECT labels match or differ. The viewer does not group files by astronomical source.
   - **Archive** undo covers only the collection loaded in this session. The prompt names the archive source when the archive provides a reliable identity. A collection can include several OBJECT aliases. Without that identity the prompt says **entire loaded dataset**. Unloaded observations, other collections, other sessions and archive files stay unchanged.

**Rotate** switches between editing and the normal analysis tools. **Analysis bounds** stays available. It is independent of the rotation **Epoch range**. Closing the tools or changing scientific tabs keeps the target, edits and undo history. Return to **Dynamic Spectrum → Rotate** to save or download.

## Save or download

- **Save in session** confirms the number of edited files in the chosen range. It verifies all selected masked products together. Only a successful batch establishes new private baselines and ends undo for those observations. If cancelled or any product fails, all selected edits and histories survive. An earlier successful save in another range remains in effect.
- **Base Opened FITS** means undo can return to the decoded input. **Base Session save** means the last verified session product. For example, rotate +5, save, then rotate +3. Undo once to reach the masked +5 result. Neither undo action can cross that save.
- **Download FITS** exports edited or session-saved observations in the range. One downloads as FITS, several as a ZIP numbered by active epoch. A download leaves working samples, undo and unsaved markers intact. **Download before closing** to keep products. Closing, replacing or expiring a workspace loses its private products. Neither action overwrites local inputs or the archive.

[RT4-117 verification, screenshots and measurements](rt4-117.md)

## Science and limits

A positive count k reads source (i + k) modulo N at output channel i. The velocity grid, rest frequencies, BBC settings and units stay fixed. A native sample remains editable when shifted to an edge. A gap between observations or outside a row's velocity coverage has no channel to rotate. Missing native samples prevent rotation. The FITS reader rejects nonfinite inputs.

For independent LHC or RHC movement the viewer derives I = (LHC + RHC)/2 and V = (RHC − LHC)/2. An independent I or V edit freezes both Stokes rows. Moving a hand leaves them frozen. Moving the pair shifts all four rows. **Recalculate I/V** discards the independent edits and their history in that range and unlocks FITS writing. Earlier hand shifts remain reversible. The two stored hands are never reconstructed from I and V.

Moving the initial padding also moves its deterministic noise mask. Actual zero measurements retain their usual uncertainty. The viewer recomputes noise for the changed rows. A new revision clears collected curves, comparisons, period searches and previous diagnostics. Run those analyses again on the current revision. Analysis bounds and the active velocity remain in place.

Only final FITS generation applies the reader's 24-channel mask at each end again. Physical edge cells are preserved byte-for-byte for ordinary unscaled FITS columns. The writer patches the two interior columns in disk order, updates an existing checksum and verifies the physical values and all decoded arrays. A write or verification failure leaves the workspace revision intact.

## Operations

User files share one private temporary backing file per dataset for the original FITS templates. Allow space for the uncompressed inputs, staging and downloads. Archive products use digest-checked members. If an archive member changed, reopen the dataset before generating a product from the new version.

Public archive rotation writes return HTTP 403 even with upload and replacement enabled. There is no public authorization switch for this operation. Until [RT4-065](https://github.com/dachshund-ncu/rt4-docs/issues/65), the private test adapter is exercised only on disposable copies. A trusted reviewer sees the exact revision, count, paths, input hashes and net channel offsets per hand. The [replacement transaction](archive-replacement-a3-report.md) retains the prior FITS, records hashes, observation identities, reviewer, UTC and outcome, and publishes one index generation. Existing viewers keep their own revision. Reopen to read a newly published version. Future authorization must check data_admin or archive_admin on the server.

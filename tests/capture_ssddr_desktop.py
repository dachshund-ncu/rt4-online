"""Capture the Desktop 1.40 GUI with the same manual settings as the browser run."""

import argparse
from pathlib import Path

import numpy as np
from PyQt6.QtCore import Qt
from PyQt6.QtTest import QTest
from PyQt6.QtWidgets import QApplication

from ncu_salsa_rt4 import initialize_astronomy
from simpleSingleDishDataReductor.UI.mainWindowWidget import mainWindowWidget
from simpleSingleDishDataReductor.UI.preferences import BbcPreferences


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--archive", required=True, type=Path)
    parser.add_argument("--astronomy", required=True, type=Path)
    parser.add_argument("--de430", required=True, type=Path)
    parser.add_argument("--scratch", required=True, type=Path)
    parser.add_argument("--screenshots", required=True, type=Path)
    parser.add_argument("--on-off", action="store_true")
    parser.add_argument("--scan-review", action="store_true", help="capture matching manual scan states and plot markers")
    parser.add_argument("--fit-shortcut", type=Path, help="save Desktop T results from scan and summary")
    args = parser.parse_args()
    args.scratch.mkdir(parents=True, exist_ok=True)
    args.screenshots.mkdir(parents=True, exist_ok=True)
    initialize_astronomy(iers_a=args.astronomy / "finals2000A.all",
                         iers_b=args.astronomy / "eopc04.1962-now",
                         ut1_iers_b=args.astronomy / "bundled-eopc04.1962-now",
                         leap_seconds=args.astronomy / "Leap_Second.dat", de430=args.de430)
    app = QApplication(["ssddr"])
    preferences = BbcPreferences(args.scratch / "preferences.ini")
    if args.scan_review or args.fit_shortcut:
        preferences.save("LHC", 3)
        preferences.save("RHC", 2)
    window = mainWindowWidget(calibrate=False, is_on_off=args.on_off, output_directory=args.scratch,
                              preferences=preferences)
    window.resize(1366, 820)
    window.show()
    window._confirm = lambda *_: True
    prefix = "desktop-on-off" if args.on_off else "desktop"

    def wait():
        app.processEvents()
        QTest.qWait(170)
        app.processEvents()

    def capture(stage):
        wait()
        assert window.grab().save(str(args.screenshots / f"{prefix}-{stage}.png"))

    window.add_archives([str(args.archive.resolve())])
    if not args.scan_review:
        capture("workspace")
    window.startup_view.table.setCurrentCell(0, 0)
    window.startup_view.open.click()
    wait()
    assert window.data is not None
    if args.fit_shortcut:
        fit_shortcut(window, wait, capture, args.fit_shortcut)
        window.close()
        app.processEvents()
        return
    if args.scan_review:
        scan_review(window, capture, wait)
        window.close()
        app.processEvents()
        return
    capture("scan")
    for pol, factor in (("LHC", 1.15), ("RHC", 1.35)):
        if pol == "RHC":
            window.changeBBCRHCActions[1].trigger()
            window._mainWindowWidget__nextScanSlot()
        window.data.setFitOrder(1)
        panel = window.scanStacker
        panel.set_mode("polyfit")
        panel.fitBoundsChannels = [[100, 650], [2800, 3700]]
        for first, last in panel.fitBoundsChannels:
            for bound in (first, last):
                panel.newScanFigure.drawVline(bound, "accepted")
        if pol == "LHC":
            capture("selection")
        panel.performPolyFit.click()
        if pol == "LHC":
            window._mainWindowWidget__setRemoveChansMode()
            panel.removeChannelsTab = [[1200, 1205]]
            panel.performRemoval.click()
        panel.addToStack.click()
        if pol == "LHC":
            capture("stack")
        panel.finishPol.click()
        wait()
        assert window.polEnd.isVisible()
        if pol == "LHC":
            capture("summary")
            axis = window.data.velTab[window.actualBBC - 1]
            scale = 4096 // len(axis)
            window.polEnd.fitBoundChannels = [[axis[100 // scale], axis[650 // scale - 1]],
                                            [axis[2800 // scale], axis[3700 // scale - 1]]]
            window.polEnd.performFit.click()
        window.polEnd.setManualCal.click()
        wait()
        window.calCoeffChanger.setText(factor)
        window.calCoeffChanger.apply.click()
        if pol == "LHC":
            capture("calibrated")
        window.polEnd.goToNextPol.click()
        wait()
    capture("final")
    window.close()
    app.processEvents()


def scan_review(window, capture, wait):
    panel = window.scanStacker
    previous_scan = window._mainWindowWidget__prevScanSlot
    window.data.setFitOrder(1)
    panel.set_mode("polyfit")
    panel.fitBoundsChannels = [[100, 650], [2800, 3700]]
    panel.performPolyFit.click()
    capture("review-undecided")
    panel.addToStack.click()
    previous_scan()
    capture("review-accepted")
    panel.removeFromStack.click()
    capture("review-rejected")

    panel.set_mode("polyfit")
    for channel in (500, 1400):
        panel.newScanFigure.drawVline(channel, "accepted")
    panel.newScanFigure.xTopCross.setValue(2250)
    panel.newScanFigure.xZoomCross.setValue(2250)
    capture("review-fit-markers")
    panel.set_mode("remove")
    for channel in (500, 1400):
        panel.newScanFigure.drawVline(channel, "removal")
    capture("review-removal-markers")
    figure = panel.newScanFigure
    print("Qt scan sidebar and plot sizes", panel.leftWidget.width(),
          [tuple(round(value) for value in (plot.vb.width(), plot.vb.height())) for plot in (figure.pTop, figure.pZoom)])

    panel.addToStack.click()
    panel.finishPol.click()
    wait()
    window.polEnd.goToNextPol.click()
    wait()
    if window.actualScanNumber != 0:
        previous_scan()
    assert window.actualScanNumber == 0
    window.data.setFitOrder(1)
    panel.set_mode("polyfit")
    panel.fitBoundsChannels = [[100, 650], [2800, 3700]]
    panel.performPolyFit.click()
    capture("review-rhc")


def fit_shortcut(window, wait, capture, destination):
    window.activateWindow()
    window.setFocus()
    wait()
    panel = window.scanStacker
    window.data.setFitOrder(1)
    panel.fitBoundsChannels = [[100, 650], [2800, 3700]]
    panel.performPolyFit.click()
    panel.fitBoundsChannels = [[120, 670], [2850, 3720]]
    QTest.keyClick(window, Qt.Key.Key_T)
    wait()
    assert window.data.fitOrder == 10 and window.data.fitBoundsChannels == [[120, 670], [2850, 3720]]
    scan_fit = window._scan_preview.fit
    capture("degree-10-scan")
    panel.addToStack.click()
    panel.finishPol.click()
    wait()
    assert window.polEnd.isVisible()
    window.data.setFitOrder(1)
    QTest.keyClick(window, Qt.Key.Key_T)
    wait()
    assert window.data.fitOrder == 10
    final = window.data._final_fit_trace
    assert final is not None
    capture("degree-10-final")
    np.savez(destination, scan_baseline=scan_fit.fit.baseline, scan_residual=scan_fit.contribution,
             final_baseline=final.polynomial, final_residual=window.data.finalFitRes,
             amplitude=window.data.totalFluxTab[2], velocity=window.data.velTab[2])


if __name__ == "__main__":
    main()

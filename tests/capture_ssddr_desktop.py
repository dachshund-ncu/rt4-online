"""Capture the Desktop 1.40 GUI with the same manual settings as the browser run."""

import argparse
from pathlib import Path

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
    args = parser.parse_args()
    args.scratch.mkdir(parents=True, exist_ok=True)
    args.screenshots.mkdir(parents=True, exist_ok=True)
    initialize_astronomy(iers_a=args.astronomy / "finals2000A.all",
                         iers_b=args.astronomy / "eopc04.1962-now",
                         ut1_iers_b=args.astronomy / "bundled-eopc04.1962-now",
                         leap_seconds=args.astronomy / "Leap_Second.dat", de430=args.de430)
    app = QApplication(["ssddr"])
    window = mainWindowWidget(calibrate=False, is_on_off=args.on_off, output_directory=args.scratch,
                              preferences=BbcPreferences(args.scratch / "preferences.ini"))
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
    capture("workspace")
    window.startup_view.table.setCurrentCell(0, 0)
    window.startup_view.open.click()
    wait()
    assert window.data is not None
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


if __name__ == "__main__":
    main()

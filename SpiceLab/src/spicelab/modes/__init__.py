from . import ablation, grid, mc, optimize

RUNNERS = {
    "grid": grid.run,
    "mc": mc.run,
    "ablation": ablation.run,
    "optimize": optimize.run,
}

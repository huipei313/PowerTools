/* 一阶热对象示例：加热功率 -> 温度。 */
#include "vp_plant.h"

int vp_abi_version(void) { return 1; }
const char *vp_params(void) { return "r_th c_th t_amb p_max"; }
const char *vp_inputs(void) { return "power"; }
const char *vp_outputs(void) { return "temp heat"; }
const char *vp_faults(void) { return "heater_open"; }
int vp_state_size(void) { return 1; }

void vp_step(double dt, const double *u, const double *p, const double *f, double *x, double *y)
{
    double r_th = p[0], c_th = p[1], t_amb = p[2], p_max = p[3];
    double heat = (u[0] > 0.5 && f[0] < 0.5) ? u[1] * p_max : 0.0;
    double k = dt / (r_th * c_th);

    x[0] = (x[0] + dt * heat / c_th) / (1.0 + k); /* x[0] 为相对环境的温升 */
    y[0] = t_amb + x[0];
    y[1] = heat;
}

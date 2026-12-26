/* VirtualPlant C 对象 ABI v1。名字列表以空格分隔，数组顺序与列表一致。 */
#ifndef VP_PLANT_H
#define VP_PLANT_H

#ifdef _WIN32
#define VP_API __declspec(dllexport)
#else
#define VP_API __attribute__((visibility("default")))
#endif

VP_API int vp_abi_version(void); /* 返回 1 */
VP_API const char *vp_params(void);
VP_API const char *vp_inputs(void);
VP_API const char *vp_outputs(void);
VP_API const char *vp_faults(void);
VP_API int vp_state_size(void); /* 状态变量个数，复位时由框架清零 */

/* u[0] 恒为 enable（0/1），u[1..] 对应 vp_inputs。 */
VP_API void vp_step(double dt, const double *u, const double *p, const double *f, double *x, double *y);

#endif

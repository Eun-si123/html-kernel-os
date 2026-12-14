#ifndef HTMLK_TASK_RUNTIME_H
#define HTMLK_TASK_RUNTIME_H
void htmlk_m4_task_probe(void);
struct htmlk_heap;
struct htmlk_vm;
void htmlk_m3_guarded_stack_probe(struct htmlk_vm *vm);
void htmlk_m3_job_worker_probe(struct htmlk_heap *heap);
#endif

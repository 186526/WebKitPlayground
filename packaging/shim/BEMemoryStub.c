typedef unsigned long long u64;

#define COMM_PAGE 0xFFFFFC000ULL

static u64 comm64(u64 off) { return *(volatile u64 *)(COMM_PAGE + off); }
static unsigned char comm8(u64 off) { return *(volatile unsigned char *)(COMM_PAGE + off); }

__attribute__((visibility("default")))
int be_memory_inline_jit_restrict_with_witness_supported(void) {
    return comm8(0x10c) != 0;
}

__attribute__((visibility("default")))
void be_memory_inline_jit_restrict_rwx_to_rw_with_witness_impl(void) {
    u64 v = comm64(0x110);
    asm volatile("msr S3_6_c15_c1_5, %0\n\tisb sy" ::"r"(v) : "memory");
}

__attribute__((visibility("default")))
void be_memory_inline_jit_restrict_rwx_to_rx_with_witness_impl(void) {
    u64 v = comm64(0x118);
    asm volatile("msr S3_6_c15_c1_5, %0\n\tisb sy" ::"r"(v) : "memory");
}

__attribute__((visibility("default")))
void be_memory_inline_jit_restrict_rwx_to_rw_with_witness(void) {
    be_memory_inline_jit_restrict_rwx_to_rw_with_witness_impl();
}

__attribute__((visibility("default")))
void be_memory_inline_jit_restrict_rwx_to_rx_with_witness(void) {
    be_memory_inline_jit_restrict_rwx_to_rx_with_witness_impl();
}

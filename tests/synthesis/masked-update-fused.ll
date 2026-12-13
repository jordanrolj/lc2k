; Generated from masked-update.ll and the verified four-NOR recipe.
target triple = "lc2k-unknown-none"
target datalayout = "e-p:32:32-i32:32-n32-S32"

@data = global [13 x i32] zeroinitializer, align 4

define i32 @kernel() {
entry:
  %old0 = load i32, ptr getelementptr ([13 x i32], ptr @data, i32 0, i32 0), align 4
  %new0 = load i32, ptr getelementptr ([13 x i32], ptr @data, i32 0, i32 4), align 4
  %mask0 = load i32, ptr getelementptr ([13 x i32], ptr @data, i32 0, i32 8), align 4
  %fused0_0_nor = xor i32 %mask0, -1
  %fused0_1 = or i32 %new0, %fused0_0_nor
  %fused0_1_nor = xor i32 %fused0_1, -1
  %fused0_2 = or i32 %old0, %mask0
  %fused0_2_nor = xor i32 %fused0_2, -1
  %fused0_3 = or i32 %fused0_1_nor, %fused0_2_nor
  %merge0 = xor i32 %fused0_3, -1
  store i32 %merge0, ptr getelementptr ([13 x i32], ptr @data, i32 0, i32 0), align 4
  %sum0 = add i32 0, %merge0
  %old1 = load i32, ptr getelementptr ([13 x i32], ptr @data, i32 0, i32 1), align 4
  %new1 = load i32, ptr getelementptr ([13 x i32], ptr @data, i32 0, i32 5), align 4
  %mask1 = load i32, ptr getelementptr ([13 x i32], ptr @data, i32 0, i32 9), align 4
  %fused1_0_nor = xor i32 %mask1, -1
  %fused1_1 = or i32 %new1, %fused1_0_nor
  %fused1_1_nor = xor i32 %fused1_1, -1
  %fused1_2 = or i32 %old1, %mask1
  %fused1_2_nor = xor i32 %fused1_2, -1
  %fused1_3 = or i32 %fused1_1_nor, %fused1_2_nor
  %merge1 = xor i32 %fused1_3, -1
  store i32 %merge1, ptr getelementptr ([13 x i32], ptr @data, i32 0, i32 1), align 4
  %sum1 = add i32 %sum0, %merge1
  %old2 = load i32, ptr getelementptr ([13 x i32], ptr @data, i32 0, i32 2), align 4
  %new2 = load i32, ptr getelementptr ([13 x i32], ptr @data, i32 0, i32 6), align 4
  %mask2 = load i32, ptr getelementptr ([13 x i32], ptr @data, i32 0, i32 10), align 4
  %fused2_0_nor = xor i32 %mask2, -1
  %fused2_1 = or i32 %new2, %fused2_0_nor
  %fused2_1_nor = xor i32 %fused2_1, -1
  %fused2_2 = or i32 %old2, %mask2
  %fused2_2_nor = xor i32 %fused2_2, -1
  %fused2_3 = or i32 %fused2_1_nor, %fused2_2_nor
  %merge2 = xor i32 %fused2_3, -1
  store i32 %merge2, ptr getelementptr ([13 x i32], ptr @data, i32 0, i32 2), align 4
  %sum2 = add i32 %sum1, %merge2
  %old3 = load i32, ptr getelementptr ([13 x i32], ptr @data, i32 0, i32 3), align 4
  %new3 = load i32, ptr getelementptr ([13 x i32], ptr @data, i32 0, i32 7), align 4
  %mask3 = load i32, ptr getelementptr ([13 x i32], ptr @data, i32 0, i32 11), align 4
  %fused3_0_nor = xor i32 %mask3, -1
  %fused3_1 = or i32 %new3, %fused3_0_nor
  %fused3_1_nor = xor i32 %fused3_1, -1
  %fused3_2 = or i32 %old3, %mask3
  %fused3_2_nor = xor i32 %fused3_2, -1
  %fused3_3 = or i32 %fused3_1_nor, %fused3_2_nor
  %merge3 = xor i32 %fused3_3, -1
  store i32 %merge3, ptr getelementptr ([13 x i32], ptr @data, i32 0, i32 3), align 4
  %sum3 = add i32 %sum2, %merge3
  ret i32 %sum3
}

target triple = "lc2k-unknown-none"
target datalayout = "e-p:32:32-i32:32-n32-S32"

@data = global [13 x i32] zeroinitializer, align 4

define i32 @kernel() {
entry:
  %old0 = load i32, ptr getelementptr ([13 x i32], ptr @data, i32 0, i32 0), align 4
  %new0 = load i32, ptr getelementptr ([13 x i32], ptr @data, i32 0, i32 4), align 4
  %mask0 = load i32, ptr getelementptr ([13 x i32], ptr @data, i32 0, i32 8), align 4
  %inv0 = xor i32 %mask0, -1
  %keep0 = and i32 %old0, %inv0
  %take0 = and i32 %new0, %mask0
  %merge0 = or i32 %keep0, %take0
  store i32 %merge0, ptr getelementptr ([13 x i32], ptr @data, i32 0, i32 0), align 4
  %sum0 = add i32 0, %merge0
  %old1 = load i32, ptr getelementptr ([13 x i32], ptr @data, i32 0, i32 1), align 4
  %new1 = load i32, ptr getelementptr ([13 x i32], ptr @data, i32 0, i32 5), align 4
  %mask1 = load i32, ptr getelementptr ([13 x i32], ptr @data, i32 0, i32 9), align 4
  %inv1 = xor i32 %mask1, -1
  %keep1 = and i32 %old1, %inv1
  %take1 = and i32 %new1, %mask1
  %merge1 = or i32 %keep1, %take1
  store i32 %merge1, ptr getelementptr ([13 x i32], ptr @data, i32 0, i32 1), align 4
  %sum1 = add i32 %sum0, %merge1
  %old2 = load i32, ptr getelementptr ([13 x i32], ptr @data, i32 0, i32 2), align 4
  %new2 = load i32, ptr getelementptr ([13 x i32], ptr @data, i32 0, i32 6), align 4
  %mask2 = load i32, ptr getelementptr ([13 x i32], ptr @data, i32 0, i32 10), align 4
  %inv2 = xor i32 %mask2, -1
  %keep2 = and i32 %old2, %inv2
  %take2 = and i32 %new2, %mask2
  %merge2 = or i32 %keep2, %take2
  store i32 %merge2, ptr getelementptr ([13 x i32], ptr @data, i32 0, i32 2), align 4
  %sum2 = add i32 %sum1, %merge2
  %old3 = load i32, ptr getelementptr ([13 x i32], ptr @data, i32 0, i32 3), align 4
  %new3 = load i32, ptr getelementptr ([13 x i32], ptr @data, i32 0, i32 7), align 4
  %mask3 = load i32, ptr getelementptr ([13 x i32], ptr @data, i32 0, i32 11), align 4
  %inv3 = xor i32 %mask3, -1
  %keep3 = and i32 %old3, %inv3
  %take3 = and i32 %new3, %mask3
  %merge3 = or i32 %keep3, %take3
  store i32 %merge3, ptr getelementptr ([13 x i32], ptr @data, i32 0, i32 3), align 4
  %sum3 = add i32 %sum2, %merge3
  ret i32 %sum3
}

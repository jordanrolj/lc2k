target triple = "lc2k-unknown-none"
target datalayout = "e-p:32:32-i32:32-n32-S32"
@state = global [2 x i32] zeroinitializer, align 4
@words = global [8 x i32] zeroinitializer, align 4
define i32 @kernel(i32 %salt) {
entry:
  %initial0 = load i32, ptr getelementptr ([2 x i32], ptr @state, i32 0, i32 0), align 4
  %initial1 = load i32, ptr getelementptr ([2 x i32], ptr @state, i32 0, i32 1), align 4
  %word0 = load i32, ptr getelementptr ([8 x i32], ptr @words, i32 0, i32 0), align 4
  %prod0 = mul i32 %initial0, 31
  %next0 = add i32 %prod0, %word0
  %word1 = load i32, ptr getelementptr ([8 x i32], ptr @words, i32 0, i32 1), align 4
  %prod1 = mul i32 %initial1, 31
  %next1 = add i32 %prod1, %word1
  %word2 = load i32, ptr getelementptr ([8 x i32], ptr @words, i32 0, i32 2), align 4
  %prod2 = mul i32 %next0, 31
  %next2 = add i32 %prod2, %word2
  %word3 = load i32, ptr getelementptr ([8 x i32], ptr @words, i32 0, i32 3), align 4
  %prod3 = mul i32 %next1, 31
  %next3 = add i32 %prod3, %word3
  %word4 = load i32, ptr getelementptr ([8 x i32], ptr @words, i32 0, i32 4), align 4
  %prod4 = mul i32 %next2, 31
  %next4 = add i32 %prod4, %word4
  %word5 = load i32, ptr getelementptr ([8 x i32], ptr @words, i32 0, i32 5), align 4
  %prod5 = mul i32 %next3, 31
  %next5 = add i32 %prod5, %word5
  %word6 = load i32, ptr getelementptr ([8 x i32], ptr @words, i32 0, i32 6), align 4
  %prod6 = mul i32 %next4, 31
  %next6 = add i32 %prod6, %word6
  %word7 = load i32, ptr getelementptr ([8 x i32], ptr @words, i32 0, i32 7), align 4
  %prod7 = mul i32 %next5, 31
  %next7 = add i32 %prod7, %word7
  store i32 %next6, ptr getelementptr ([2 x i32], ptr @state, i32 0, i32 0), align 4
  store i32 %next7, ptr getelementptr ([2 x i32], ptr @state, i32 0, i32 1), align 4
  %subtotal = add i32 %next6, %next7
  %total = add i32 %subtotal, %salt
  ret i32 %total
}

// SPDX-License-Identifier: Apache-2.0 WITH LLVM-exception
#ifndef LLVM_LIB_TARGET_LC2K_RECIPES_H
#define LLVM_LIB_TARGET_LC2K_RECIPES_H
#include "llvm/ADT/ArrayRef.h"
#include "llvm/ADT/StringRef.h"
#include <string>

namespace llvm {
class Instruction;
class Module;
class raw_ostream;
enum class RecipeOpcode { ADD, NOR };
struct RecipeStep {
  RecipeOpcode Opcode;
  unsigned A, B;
};
struct Recipe {
  StringRef Operation, ID;
  ArrayRef<RecipeStep> Steps;
  unsigned Demand;
};
struct Operation {
  enum { Native, Eligible, Runtime, Unsupported } Kind;
  std::string Key;
  const char *Classification;
};
Operation classifyLC2KOperation(const Instruction &I);
std::string lc2kSite(unsigned Block, unsigned Index);
ArrayRef<Recipe> lc2kRecipes();
void discoverLC2KOperations(const Module &M, raw_ostream &OS);
}
#endif

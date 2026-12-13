// SPDX-License-Identifier: Apache-2.0 WITH LLVM-exception
#ifndef LLVM_LIB_TARGET_LC2K_RECIPES_H
#define LLVM_LIB_TARGET_LC2K_RECIPES_H
#include "llvm/ADT/StringRef.h"
#include "llvm/Support/JSON.h"
#include <string>
namespace llvm {
class Instruction;
class CallBase;
class Function;
class Module;
class ModulePass;
namespace lc2k {
// Exported SSA references: 0=reserved zero, 1..Arity=inputs, then one fresh
// result per instruction. Only the offline verifier/exporter creates this data.
struct RecipeInstruction {
  unsigned Opcode, A, B;
}; // 0=ADD, 1=NOR.
struct Recipe {
  const char *OperationKey;
  const char *CandidateID;
  unsigned Arity;
  unsigned Output;
  const RecipeInstruction *Instructions;
  unsigned Count;
  unsigned Demand[4];
};
bool synthesisEnabled();
bool generatedPoolValid();
StringRef generatedPoolReason();
StringRef generatedPoolHash();
const Recipe *lookupRecipe(StringRef Key);
/// Empty for native/outside-vocabulary operations. Does not accept flags.
std::string eligibleOperationKey(const Instruction &I);
json::Object discoverOperations(const Module &M);
/// The opaque marker is introduced only after original module validation.
/// LowerCall recognizes it and emits real machine nodes, never a runtime call.
ModulePass *createRecipePreparationPass();
StringRef markerPrefix();
Function *getGeneratedMarker(Module &M, StringRef Key, unsigned Arity);
std::string operationKeyFromMarker(const Function &F);
void emitSelectionDiagnostic(const Recipe &R, bool StructuredComponent);
// The algorithm is prescribed. Only its AND component is searched; the entire
// template has separate invariant/termination evidence in the offline export.
bool structuredMulAvailable();
const Recipe *structuredMulAndRecipe();
StringRef structuredMulTemplateID();
StringRef structuredMulTemplateHash();
StringRef structuredMulProofHash();
json::Object structuredMulDescription(StringRef SiteID, StringRef Boundary);
void expandStructuredMultiply(Instruction &Mul, unsigned SiteIndex);
void emitStructuredSelectionDiagnostic(const CallBase &Call);
json::Object structuredCallContext(const Instruction &I);
} // namespace lc2k
} // namespace llvm
#endif

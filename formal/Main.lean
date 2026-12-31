/-
  FisherLab V3.0 — CLI batch evaluator (`fisherlab_eval`).
  Uses built-in `Lean.Data.Json` (zero external dependencies) to parse `--batch-json`
  requests from stdin and emit exact integer basis-point evaluations matching
  `contracts/fisherlab-v1/fisherlab-v1.schema.json`.
  Zero network, zero env keys, zero filesystem writes.
-/
import Lean.Data.Json
import FisherLab.Private
import FisherLab.Types
import FisherLab.Eval
import FisherLab.Expr
import FisherLab.Mechanisms
import FisherLab.Compose

open Lean (Json)
open FisherLab

private def getNatD (j : Json) (k : String) (d : Nat) : Nat :=
  match j.getObjValAs? Nat k with
  | .ok v => v
  | .error _ => d

private def getIntD (j : Json) (k : String) (d : Int) : Int :=
  match j.getObjValAs? Int k with
  | .ok v => v
  | .error _ => d

private def getBoolD (j : Json) (k : String) (d : Bool) : Bool :=
  match j.getObjValAs? Bool k with
  | .ok v => v
  | .error _ => d

private def getOptNat (j : Json) (k : String) : Option Nat :=
  match j.getObjVal? k with
  | .ok Json.null => none
  | .ok v =>
      match v.getNat? with
      | .ok n => some n
      | .error _ => none
  | .error _ => none

private def getStrD (j : Json) (k : String) (d : String) : String :=
  match j.getObjValAs? String k with
  | .ok v => v
  | .error _ => d

private def parseObs (j : Json) : Obs :=
  { need := getNatD j "need" 5000
  , timeAccess := getNatD j "time_access" 5000
  , costSensitivity := getNatD j "cost_sensitivity" 5000
  , trustBp := getNatD j "trust_bp" 5000
  , digitalAccess := getNatD j "digital_access" 5000
  , verifyTendency := getNatD j "verify_tendency" 5000
  , expressionThreshold := getNatD j "expression_threshold" 5000
  , peerSensitivity := getNatD j "peer_sensitivity" 5000
  , channelFit := getNatD j "channel_fit" 5000
  , hasAssistance := getBoolD j "has_assistance" false
  , hasDocs := getBoolD j "has_docs" true
  , isDirectInst := getBoolD j "is_direct_inst" false
  , senderIsBroker := getBoolD j "sender_is_broker" false
  , hasUpstreamReceipt := getBoolD j "has_upstream_receipt" false
  , sourceCredibility := getNatD j "source_credibility" 6000
  , isolationSensitivity := getNatD j "isolation_sensitivity" 5000
  , thresholdTau := getNatD j "threshold_tau" 5000
  , ownStanceDir := getIntD j "own_stance_dir" 0
  , obsCompletedShare := getOptNat j "obs_completed_share"
  , obsOpposeShare := getOptNat j "obs_oppose_share" }

private def channelName : Channel → String
  | .reach => "reach"
  | .speak => "speak"
  | .apply => "apply"
  | .relay => "relay"

private def parseField : String → Option ObsField
  | "need" => some .need
  | "time_access" => some .timeAccess
  | "cost_sensitivity" => some .costSensitivity
  | "trust_bp" => some .trustBp
  | "digital_access" => some .digitalAccess
  | "verify_tendency" => some .verifyTendency
  | "expression_threshold" => some .expressionThreshold
  | "peer_sensitivity" => some .peerSensitivity
  | "channel_fit" => some .channelFit
  | "has_assistance" => some .hasAssistance
  | "has_docs" => some .hasDocs
  | "is_direct_inst" => some .isDirectInst
  | "sender_is_broker" => some .senderIsBroker
  | "has_upstream_receipt" => some .hasUpstreamReceipt
  | "source_credibility" => some .sourceCredibility
  | "isolation_sensitivity" => some .isolationSensitivity
  | "threshold_tau" => some .thresholdTau
  | _ => none

private def parseExpr (params : Json) (o : Obs) : Nat → Json → Option Expr
  | 0, _ => none
  | fuel+1, j => do
    let op := getStrD j "op" ""
    let name := getStrD j "name" ""
    let arg := fun (k : String) => (j.getObjVal? k).toOption.bind (parseExpr params o fuel)
    match op with
    | "const" =>
      match j.getObjValAs? Bool "value" with
      | .ok b => return .constBool b
      | _ => return .constInt (← (j.getObjValAs? Int "value").toOption)
    | "param" => return .constInt (← (params.getObjValAs? Int name).toOption)
    | "field" | "has" =>
      if name == "obs_completed_share" || name == "obs_oppose_share" then
        let v := if name == "obs_completed_share" then o.obsCompletedShare else o.obsOpposeShare
        if op == "has" then return .constBool v.isSome
        return .constInt (v.getD 0)
      let f ← parseField name
      if op == "has" then return .constBool true
      if booleanField f then return .fieldBool f
      return .fieldNat f
    | "if" => return .iteB (← arg "cond") (← arg "then") (← arg "else")
    | "neg" => return .negI (← arg "arg")
    | "not" => return .notB (← arg "arg")
    | _ =>
      let a ← arg "left"
      let b ← arg "right"
      match op with
      | "and" => return .andB a b
      | "or" => return .orB a b
      | "lt" => return .lt a b
      | "ge" => return .ge a b
      | "min" => return .minI a b
      | "max" => return .maxI a b
      | "mulBP" => return .mul a b
      | "boundedAdd" => return .boundedAdd a b
      | _ => none

private def evalCardDelta (card : Json) (obs : Obs) : Option (String × Delta) :=
  let enabled := getBoolD card "enabled" true
  if !enabled then none
  else
    let id := getStrD card "id" ""
    let params := match card.getObjVal? "params" with | .ok p => p | .error _ => Json.mkObj []
    let w := getNatD params "w" 2000
    match id with
    | "threshold" =>
        let tau := getNatD params "tau" obs.thresholdTau
        some (id, Mechanisms.thresholdDelta w tau obs.peerSensitivity obs.obsCompletedShare)
    | "spiral" =>
        let iso := getNatD params "isolation_sensitivity" obs.isolationSensitivity
        some (id, Mechanisms.spiralDelta w iso obs.ownStanceDir obs.obsOpposeShare)
    | "two_step" =>
        let cred := getNatD params "source_credibility" obs.sourceCredibility
        some (id, Mechanisms.twoStepDelta w obs.isDirectInst obs.senderIsBroker obs.hasUpstreamReceipt cred)
    | "net_benefit" =>
        some (id, Mechanisms.netBenefitDelta w (getNatD params "pi" 6000) (getNatD params "benefit" 7000) (getNatD params "cost" 4000))
    | "loss_aversion" =>
        some (id, Mechanisms.lossAversionDelta w (getNatD params "value" 5000) (getNatD params "ref" 5000) (getNatD params "lambda_bp" 20000))
    | "admin_burden" =>
        some (id, Mechanisms.adminBurdenDelta w (getNatD params "learning" 3000) (getNatD params "compliance" 3000) (getNatD params "psychological" 3000) obs.costSensitivity)
    | _ => do
        let e ← parseExpr params obs 8 (← (card.getObjVal? "expr").toOption)
        guard (checked e)
        let ch ← match getStrD card "channel" "" with
          | "apply" => some Channel.apply
          | "reach" => some Channel.reach
          | "relay" => some Channel.relay
          | "speak" => some Channel.speak
          | _ => none
        return (id, ⟨ch, checkedDelta obs e⟩)

private def probsToJson (p : ChannelProbs) : Json :=
  Json.mkObj [
    ("reach", Json.num p.reach),
    ("speak", Json.num p.speak),
    ("apply", Json.num p.apply),
    ("relay", Json.num p.relay)
  ]

private def processRow (stage : String) (cards : Array Json) (row : Json) : Json :=
  let rid := getStrD row "row_id" ""
  let obsJ := match row.getObjVal? "obs" with | .ok o => o | .error _ => row
  let obs := parseObs obsJ
  let base := baseProbs obs
  let cards := cards.filter fun c => !["polarization","zealot"].contains (getStrD c "id" "")
  let valid := cards.all fun c => !(getBoolD c "enabled" true) || (evalCardDelta c obs).isSome
  let kept : List (String × Delta) := cards.toList.filterMap fun c =>
    match evalCardDelta c obs with
    | some (cid, d) =>
        let chOk := if stage == "deliver" then d.channel == Channel.reach else d.channel != Channel.reach
        if chOk then some (cid,d) else none
    | none => none
  let deltas := kept.map Prod.snd
  let finalP := aggregateDeltas base deltas
  let contribsJson := kept.map fun (cid, d) =>
    Json.mkObj [("id", Json.str cid), ("channel", Json.str (channelName d.channel)), ("delta", Lean.toJson d.value)]
  let draws := (row.getObjVal? "draws").toOption.getD Json.null
  let aware := obs.hasUpstreamReceipt
  let svc := getStrD row "service" "none"
  let allowedJson := Json.mkObj [
    ("reach", Json.bool (fireGate (getNatD draws "reach" 0) finalP.reach)),
    ("speak", Json.bool (aware && fireGate (getNatD draws "speak" 0) finalP.speak)),
    ("relay", Json.bool (aware && fireGate (getNatD draws "relay" 0) finalP.relay)),
    ("apply", Json.bool (aware && (svc == "none" || svc == "blocked") && fireGate (getNatD draws "apply" 0) finalP.apply))
  ]
  Json.mkObj [
    ("row_id", Json.str rid), ("checked", Json.bool valid),
    ("base_bp", probsToJson base),
    ("contributions", Json.arr contribsJson.toArray),
    ("final_bp", probsToJson finalP),
    ("allowed", allowedJson)
  ]

def main (args : List String) : IO UInt32 := do
  if args.contains "--version" then
    IO.println "{\"schema\":\"fisherlab-formal-1\",\"version\":\"0.2.0\"}"
    return 0
  if args.contains "--batch-json" then
    let stdin ← IO.getStdin
    let body ← stdin.readToEnd
    match Json.parse body with
    | .error err =>
        IO.println (Json.mkObj [("error", Json.str s!"parse_error: {err}")]).compress
        return 1
    | .ok req =>
        let schema := getStrD req "schema" ""
        if schema != "fisherlab-formal-1" then
          IO.println (Json.mkObj [("error", Json.str "schema_mismatch")]).compress
          return 1
        let planHash := getStrD req "plan_hash" ""
        let stage := getStrD req "stage" "decide"
        let rnd := getNatD req "round" 0
        let cards := match req.getObjValAs? (Array Json) "locked_plan" with
          | .ok arr => arr
          | .error _ => #[]
        let rows := match req.getObjValAs? (Array Json) "rows" with
          | .ok arr => arr
          | .error _ => #[]
        let outRows := if stage == "private" then rows.map (fun r =>
          Lean.toJson (Private.evolve (getNatD r "prior" 0) (getNatD r "trust" 0)
            (getNatD r "weight" 0) (getNatD r "same" 0) (getNatD r "cross" 0)
            (getIntD r "base" 0) (getBoolD r "fixed" false)))
          else rows.map (processRow stage cards)
        let resp := Json.mkObj [
          ("schema", Json.str schema),
          ("plan_hash", Json.str planHash),
          ("stage", Json.str stage),
          ("round", Json.num rnd),
          ("rows", Json.arr outRows)
        ]
        IO.println resp.compress
        return 0
  IO.println "usage: fisherlab_eval --version | --batch-json"
  return 1

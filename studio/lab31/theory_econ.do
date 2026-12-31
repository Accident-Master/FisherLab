version 18
assert c(stata_version)==18 & c(MP)==1
set more off
set type double
set seed 3321807
set sortseed 3321807
set processors 1
local random @RANDOM@
local last @END@
local at @AT@

foreach cmd in reghdfe csdid did_imputation eventstudyinteract bacondecomp estout {
    capture which `cmd'
}

import delimited using econ_theory.csv, clear numericcols(_all) asdouble
isid id t
sort id t

frame create rob_res str28 estimator str24 outcome str28 term double(n units end_r coef se lo hi p r2 rc) str48 reason
frame create th_res str28 test_id str20 theory_id str24 outcome str28 term double(n units coef se lo hi p rc) str48 reason
frame create bacon_res str40 comp_type double(weight dd_est rc) str48 reason

capture program drop emit_rob
program define emit_rob
    args est out term end_r rc reason
    if `rc' {
        frame post rob_res ("`est'") ("`out'") ("`term'") (0) (0) (`end_r') (.) (.) (.) (.) (.) (.) (`rc') ("`reason'")
        exit
    }
    capture quietly lincom `term', level(95)
    local er=_rc
    if !`er' & (missing(r(estimate),r(se)) | r(se)<=1e-12) local er=498
    if `er' {
        frame post rob_res ("`est'") ("`out'") ("`term'") (e(N)) (e(N_clust)) (`end_r') (.) (.) (.) (.) (.) (.) (`er') ("degenerate_se")
        exit
    }
    frame post rob_res ("`est'") ("`out'") ("`term'") (e(N)) (e(N_clust)) (`end_r') (r(estimate)) (r(se)) (r(lb)) (r(ub)) (r(p)) (e(r2)) (0) ("ok")
end

capture program drop emit_th
program define emit_th
    args tid thid out term rc reason
    if `rc' {
        frame post th_res ("`tid'") ("`thid'") ("`out'") ("`term'") (0) (0) (.) (.) (.) (.) (.) (`rc') ("`reason'")
        exit
    }
    capture quietly lincom `term', level(95)
    local er=_rc
    if !`er' & (missing(r(estimate),r(se)) | r(se)<=1e-12) local er=498
    if `er' {
        frame post th_res ("`tid'") ("`thid'") ("`out'") ("`term'") (e(N)) (e(N_clust)) (.) (.) (.) (.) (.) (`er') ("degenerate_se")
        exit
    }
    frame post th_res ("`tid'") ("`thid'") ("`out'") ("`term'") (e(N)) (e(N_clust)) (r(estimate)) (r(se)) (r(lb)) (r(ub)) (r(p)) (0) ("ok")
end

* ============================================================================
* 1. Multi-Estimator Progressive Matrix & Staggered DID Robustness (R14)
* ============================================================================
preserve
keep if t<=`last' & !missing(out)
bysort id: gen byte __cnt=_N
keep if __cnt==(`last'+1)
drop __cnt
quietly summarize out
local out_var=(r(N)>=20 & r(min)<r(max))
if `out_var' {
    xtset id t
    if `random' {
        gen D=group0*post
        quietly count if t==0 & group0==1
        local treated_n=r(N)
        quietly count if t==0 & group0==0
        local control_n=r(N)
        quietly summarize D
        if r(min)<r(max) & `treated_n'>=5 & `control_n'>=5 & `at'>0 & `at'<=`last' {
            capture noisily regress out D group0 post, vce(cluster id)
            emit_rob "pooled_ols" "out" "D" `last' `=_rc' "ols_failed"
            capture noisily reghdfe out D post, absorb(id) vce(cluster id)
            emit_rob "unit_fe" "out" "D" `last' `=_rc' "unit_fe_failed"
            capture noisily reghdfe out D, absorb(id t) vce(cluster id)
            emit_rob "twfe_id" "out" "D" `last' `=_rc' "twfe_failed"
            capture noisily reghdfe out D, absorb(id t) vce(cluster comm)
            emit_rob "twfe_comm" "out" "D" `last' `=_rc' "twfe_comm_failed"
            capture noisily regress out D group0 c.cost_c c.digital_c c.peer_c c.verify_c i.t, vce(cluster id)
            emit_rob "ols_controls" "out" "D" `last' `=_rc' "ols_ctrl_failed"
        }
        else {
            emit_rob "twfe_id" "out" "D" `last' 2000 "no_support"
        }
    }
    else {
        * Observe staggered adoption: enforce cohort >=5 and >=5 not-yet-treated controls at end_use
        drop if missing(g)
        bysort g: gen __gn=_N/(`last'+1)
        drop if g>0 & __gn<5
        drop __gn
        local end_use=`last'
        quietly count if t==0 & (g==0 | g>`end_use')
        while `end_use'>0 & r(N)<5 {
            local --end_use
            quietly count if t==0 & (g==0 | g>`end_use')
        }
        keep if t<=`end_use'
        quietly count if t==0 & g>0 & g<=`end_use'
        local n_tr=r(N)
        quietly count if t==0 & g==0
        local n_nev=r(N)
        if `end_use'>=`at' & `n_tr'>=5 {
            gen tt=t+1
            gen gg=cond(g>0 & g<=`end_use',g+1,0)
            gen byte D_obs=(g>0 & t>=g)
            * (1) Reference TWFE (explicitly labeled for staggered negative-weight comparison)
            capture noisily reghdfe out D_obs, absorb(id t) vce(cluster id)
            emit_rob "twfe_ref" "out" "D_obs" `end_use' `=_rc' "twfe_failed"
            * (2) Callaway & Sant'Anna (2021) DR notyet
            capture noisily csdid out, ivar(id) time(tt) gvar(gg) method(dr) notyet analytical pointwise
            local er=_rc
            if !`er' {
                local cs_n=e(N)
                quietly count if t==0
                local cs_u=r(N)
                capture noisily estat simple
                if !_rc {
                    matrix B=r(table)
                    scalar __c=B[1,1]
                    scalar __s=cond(missing(B[2,1])|B[2,1]<=1e-12,.,B[2,1])
                    frame post rob_res ("csdid_dr") ("out") ("ATT") (`cs_n') (`cs_u') (`end_use') (__c) (__s) (cond(missing(__s),.,B[5,1])) (cond(missing(__s),.,B[6,1])) (cond(missing(__s),.,B[4,1])) (.) (0) ("ok")
                }
                else {
                    frame post rob_res ("csdid_dr") ("out") ("ATT") (`cs_n') (`cs_u') (`end_use') (.) (.) (.) (.) (.) (.) (`=_rc') ("estat_failed")
                }
            }
            else {
                frame post rob_res ("csdid_dr") ("out") ("ATT") (0) (0) (`end_use') (.) (.) (.) (.) (.) (.) (`er') ("csdid_failed")
            }
            * (3) Borusyak, Jaravel & Spiess (2024) did_imputation
            capture which did_imputation
            if !_rc {
                gen g_imp=cond(g>0 & g<=`end_use', g, .)
                capture noisily did_imputation out id t g_imp, autosample
                local er=_rc
                if !`er' {
                    capture quietly lincom tau, level(95)
                    if !_rc & !missing(r(estimate),r(se)) & r(se)>1e-12 {
                        scalar __b_est=r(estimate)
                        scalar __b_se=r(se)
                        scalar __b_lb=r(lb)
                        scalar __b_ub=r(ub)
                        scalar __b_p=r(p)
                        local b_n=e(N)
                        quietly count if e(sample) & t==0
                        local b_u=r(N)
                        frame post rob_res ("bjs_imputation") ("out") ("tau") (`b_n') (`b_u') (`end_use') (__b_est) (__b_se) (__b_lb) (__b_ub) (__b_p) (.) (0) ("ok")
                    }
                    else {
                        frame post rob_res ("bjs_imputation") ("out") ("tau") (0) (0) (`end_use') (.) (.) (.) (.) (.) (.) (498) ("degenerate_se")
                    }
                }
                else {
                    frame post rob_res ("bjs_imputation") ("out") ("tau") (0) (0) (`end_use') (.) (.) (.) (.) (.) (.) (`er') ("bjs_failed")
                }
            }
            else {
                frame post rob_res ("bjs_imputation") ("out") ("tau") (0) (0) (`end_use') (.) (.) (.) (.) (.) (.) (199) ("pkg_missing")
            }
            * (4) Sun & Abraham (2021) eventstudyinteract (requires never-treated cohort)
            capture which eventstudyinteract
            if !_rc & `n_nev'>=5 {
                gen byte never_t=(g==0 | g>`end_use')
                local post_vars ""
                local lead_vars ""
                local rel_all ""
                forvalues k=0/`end_use' {
                    local nm "rp`k'"
                    gen byte `nm'=(g>0 & g<=`end_use' & t-g==`k')
                    quietly summarize `nm'
                    if r(sum)>0 {
                        local post_vars "`post_vars' `nm'"
                        local rel_all "`rel_all' `nm'"
                    }
                    else drop `nm'
                }
                forvalues k=2/`end_use' {
                    local nm "rm`k'"
                    gen byte `nm'=(g>0 & g<=`end_use' & g-t==`k')
                    quietly summarize `nm'
                    if r(sum)>0 {
                        local lead_vars "`lead_vars' `nm'"
                        local rel_all "`rel_all' `nm'"
                    }
                    else drop `nm'
                }
                if "`post_vars'"!="" {
                    capture noisily eventstudyinteract out `rel_all', cohort(g) control_cohort(never_t) absorb(id t) vce(cluster id)
                    local er=_rc
                    if !`er' {
                        matrix b_sa=e(b_iw)
                        matrix V_sa=e(V_iw)
                        local np : word count `post_vars'
                        * Simple average of estimated post event-time effects via delta method
                        local names_sa : colnames b_sa
                        matrix w=J(1, colsof(b_sa), 0)
                        local c_used=0
                        local col_i=0
                        foreach cn of local names_sa {
                            local ++col_i
                            if substr("`cn'",1,2)=="rp" {
                                matrix w[1,`col_i']=1
                                local ++c_used
                            }
                        }
                        if `c_used'>0 {
                            matrix w=w/`c_used'
                            matrix __sa_m1=w*b_sa'
                            matrix __sa_m2=w*V_sa*w'
                            scalar __sab=__sa_m1[1,1]
                            scalar __sas=sqrt(__sa_m2[1,1])
                            if !missing(__sab,__sas) & __sas>1e-12 {
                                scalar __sap=2*normal(-abs(__sab/__sas))
                                frame post rob_res ("sa_iw") ("out") ("ATT_post_avg") (e(N)) (`n_tr'+`n_nev') (`end_use') (__sab) (__sas) (__sab-invnormal(.975)*__sas) (__sab+invnormal(.975)*__sas) (__sap) (.) (0) ("ok")
                            }
                            else {
                                frame post rob_res ("sa_iw") ("out") ("ATT_post_avg") (0) (0) (`end_use') (.) (.) (.) (.) (.) (.) (498) ("degenerate_se")
                            }
                        }
                    }
                    else {
                        frame post rob_res ("sa_iw") ("out") ("ATT_post_avg") (0) (0) (`end_use') (.) (.) (.) (.) (.) (.) (`er') ("sa_failed")
                    }
                }
            }
            else {
                frame post rob_res ("sa_iw") ("out") ("ATT_post_avg") (0) (0) (`end_use') (.) (.) (.) (.) (.) (.) (2000) ("no_never_treated")
            }
            * (5) Goodman-Bacon (2021) decomposition (R16)
            capture which bacondecomp
            quietly levelsof g if g>0 & g<=`end_use', local(glevs)
            local ng : word count `glevs'
            if !_rc & `ng'>=2 {
                capture noisily bacondecomp out D_obs, ddetail stub(bc_) nograph
                if !_rc {
                    capture confirm variable bc_S bc_B bc_cgroup
                    if !_rc {
                        quietly summarize bc_S if !missing(bc_B, bc_cgroup)
                        scalar __wt_tot=r(sum)
                        if __wt_tot>0 {
                            quietly levelsof bc_cgroup if !missing(bc_S, bc_B), local(bc_cats)
                            foreach cc of local bc_cats {
                                local clab : label (bc_cgroup) `cc'
                                quietly summarize bc_S if bc_cgroup==`cc' & !missing(bc_B)
                                if r(N)>0 & r(sum)>0 {
                                    scalar __ws=r(sum)
                                    gen double __bcp=bc_S*bc_B if bc_cgroup==`cc'
                                    quietly summarize __bcp
                                    scalar __ds=r(sum)/__ws
                                    drop __bcp
                                    frame post bacon_res ("`clab'") (__ws/__wt_tot) (__ds) (0) ("ok")
                                }
                            }
                        }
                    }
                }
                else {
                    frame post bacon_res ("unavailable") (.) (.) (`=_rc') ("bacon_failed")
                }
            }
            else {
                frame post bacon_res ("unavailable") (.) (.) (2000) ("need_2plus_cohorts")
            }
        }
        else {
            frame post rob_res ("csdid_dr") ("out") ("ATT") (0) (0) (`end_use') (.) (.) (.) (.) (.) (.) (2000) ("no_support")
        }
    }
}
else {
    frame post rob_res ("all") ("out") ("D") (0) (0) (`last') (.) (.) (.) (.) (.) (.) (2000) ("zero_variance")
}
restore

* ============================================================================
* 2. Theory-Specific Mechanism Econometric Tests (R15) — ALL 8 Theories
* ============================================================================

* (A) Spiral of Silence: minority vs majority speaking + isolation interaction
preserve
keep if t<=`last' & aware==1 & !missing(expressed, minor_flag) & minor_flag!=.
quietly count if minor_flag==1
local n1=r(N)
quietly count if minor_flag==0
local n0=r(N)
quietly summarize expressed
if `n1'>=5 & `n0'>=5 & r(min)<r(max) {
    capture noisily regress expressed minor_flag, vce(cluster id)
    emit_th "spiral_gap" "spiral" "expressed" "minor_flag" `=_rc' "reg_failed"
    quietly summarize iso_c
    if r(min)<r(max) {
        gen double m_iso=minor_flag*iso_c
        capture noisily regress expressed minor_flag iso_c m_iso i.t, vce(cluster id)
        emit_th "spiral_iso_inter" "spiral" "expressed" "m_iso" `=_rc' "reg_failed"
    }
    else emit_th "spiral_iso_inter" "spiral" "expressed" "m_iso" 2000 "zero_iso_var"
}
else {
    emit_th "spiral_gap" "spiral" "expressed" "minor_flag" 2000 "insufficient_minor_or_var"
    emit_th "spiral_iso_inter" "spiral" "expressed" "m_iso" 2000 "insufficient_minor_or_var"
}
restore

* (B) Group Polarization: paired change in |attitude_bp - 5000| & extreme share
preserve
keep if t==`last' & aware==1 & !missing(att_dist_delta)
quietly count
if r(N)>=10 {
    quietly summarize att_dist_delta
    if r(min)<r(max) {
        capture quietly ttest att_dist_delta == 0
        if !_rc & !missing(r(mu_1), r(se)) & r(se)>1e-12 {
            frame post th_res ("pol_dist_change") ("polarization") ("att_dist_delta") ("mean_diff") (r(N_1)) (r(N_1)) (r(mu_1)) (r(se)) (r(mu_1)-invttail(r(df_t),.025)*r(se)) (r(mu_1)+invttail(r(df_t),.025)*r(se)) (r(p)) (0) ("ok")
        }
        else emit_th "pol_dist_change" "polarization" "att_dist_delta" "mean_diff" 498 "degenerate_se"
    }
    else emit_th "pol_dist_change" "polarization" "att_dist_delta" "mean_diff" 2000 "zero_var"
    quietly summarize extreme_delta
    if r(min)<r(max) {
        capture quietly ttest extreme_delta == 0
        if !_rc & !missing(r(mu_1), r(se)) & r(se)>1e-12 {
            frame post th_res ("pol_extreme_change") ("polarization") ("extreme_delta") ("mean_diff") (r(N_1)) (r(N_1)) (r(mu_1)) (r(se)) (r(mu_1)-invttail(r(df_t),.025)*r(se)) (r(mu_1)+invttail(r(df_t),.025)*r(se)) (r(p)) (0) ("ok")
        }
        else emit_th "pol_extreme_change" "polarization" "extreme_delta" "mean_diff" 498 "degenerate_se"
    }
    else emit_th "pol_extreme_change" "polarization" "extreme_delta" "mean_diff" 2000 "zero_var"
}
else {
    emit_th "pol_dist_change" "polarization" "att_dist_delta" "mean_diff" 2000 "too_few_aware"
    emit_th "pol_extreme_change" "polarization" "extreme_delta" "mean_diff" 2000 "too_few_aware"
}
restore

* (C) Two-Step Flow: indirect (social broker/peer) vs direct (institution) first exposure
preserve
keep if t==`last' & aware==1 & !missing(indirect_first, att_delta)
quietly count if indirect_first==1
local ni=r(N)
quietly count if indirect_first==0
local nd=r(N)
if `ni'>=5 & `nd'>=5 {
    quietly summarize att_delta
    if r(min)<r(max) {
        capture noisily regress att_delta indirect_first, vce(robust)
        emit_th "two_step_att" "two_step" "att_delta" "indirect_first" `=_rc' "reg_failed"
    }
    else emit_th "two_step_att" "two_step" "att_delta" "indirect_first" 2000 "zero_var"
    quietly summarize completed
    if r(min)<r(max) {
        capture noisily regress completed indirect_first, vce(robust)
        emit_th "two_step_act" "two_step" "completed" "indirect_first" `=_rc' "reg_failed"
    }
    else emit_th "two_step_act" "two_step" "completed" "indirect_first" 2000 "zero_var"
}
else {
    emit_th "two_step_att" "two_step" "att_delta" "indirect_first" 2000 "insufficient_direct_or_indirect"
    emit_th "two_step_act" "two_step" "completed" "indirect_first" 2000 "insufficient_direct_or_indirect"
}
restore

* (D) Zealot / Committed Minority: net attitude shift strictly among non-zealots
preserve
keep if t==`last' & aware==1 & fixed_stance==0 & !missing(att_delta)
quietly count
if r(N)>=10 {
    quietly summarize att_delta
    if r(min)<r(max) {
        capture quietly ttest att_delta == 0
        if !_rc & !missing(r(mu_1), r(se)) & r(se)>1e-12 {
            frame post th_res ("zealot_outer_shift") ("zealot") ("att_delta") ("mean_diff") (r(N_1)) (r(N_1)) (r(mu_1)) (r(se)) (r(mu_1)-invttail(r(df_t),.025)*r(se)) (r(mu_1)+invttail(r(df_t),.025)*r(se)) (r(p)) (0) ("ok")
        }
        else emit_th "zealot_outer_shift" "zealot" "att_delta" "mean_diff" 498 "degenerate_se"
    }
    else emit_th "zealot_outer_shift" "zealot" "att_delta" "mean_diff" 2000 "zero_var"
}
else emit_th "zealot_outer_shift" "zealot" "att_delta" "mean_diff" 2000 "too_few_nonzealot"
restore

* (E) Threshold Collective Action: acted ~ peer_exposure (TWFE, notes reflection risk)
preserve
keep if t<=`last' & !missing(acted, peer_exposure)
quietly summarize acted
local a_ok=(r(N)>=20 & r(min)<r(max))
quietly summarize peer_exposure
local p_ok=(r(N)>=20 & r(min)<r(max))
if `a_ok' & `p_ok' {
    capture noisily reghdfe acted peer_exposure, absorb(id t) vce(cluster id)
    emit_th "threshold_peer" "threshold" "acted" "peer_exposure" `=_rc' "reg_failed"
}
else emit_th "threshold_peer" "threshold" "acted" "peer_exposure" 2000 "zero_var_or_obs"
restore

* (F) Administrative Burden: has_docs & cost_sensitivity on blocked/completed
preserve
keep if t==`last' & aware==1 & !missing(blocked, completed, has_docs, cost_c)
quietly count
if r(N)>=10 {
    quietly summarize has_docs
    local d_var=(r(min)<r(max))
    quietly summarize blocked
    local b_var=(r(min)<r(max))
    quietly summarize completed
    local c_var=(r(min)<r(max))
    if `d_var' & `b_var' {
        capture noisily regress blocked has_docs, vce(robust)
        emit_th "burden_docs_blk" "admin_burden" "blocked" "has_docs" `=_rc' "reg_failed"
    }
    else emit_th "burden_docs_blk" "admin_burden" "blocked" "has_docs" 2000 "zero_docs_or_blk_var"
    if `d_var' & `c_var' {
        capture noisily regress completed has_docs, vce(robust)
        emit_th "burden_docs_cmp" "admin_burden" "completed" "has_docs" `=_rc' "reg_failed"
    }
    else emit_th "burden_docs_cmp" "admin_burden" "completed" "has_docs" 2000 "zero_docs_or_cmp_var"
    quietly summarize cost_c
    if r(min)<r(max) & `b_var' {
        capture noisily regress blocked cost_c, vce(robust)
        emit_th "burden_cost_blk" "admin_burden" "blocked" "cost_c" `=_rc' "reg_failed"
    }
    else emit_th "burden_cost_blk" "admin_burden" "blocked" "cost_c" 2000 "zero_cost_or_blk_var"
}
else {
    emit_th "burden_docs_blk" "admin_burden" "blocked" "has_docs" 2000 "too_few_aware"
    emit_th "burden_docs_cmp" "admin_burden" "completed" "has_docs" 2000 "too_few_aware"
    emit_th "burden_cost_blk" "admin_burden" "blocked" "cost_c" 2000 "too_few_aware"
}
restore

* (G) Loss Aversion: cost_sensitivity & verify_tendency on completed
preserve
keep if t==`last' & aware==1 & !missing(completed, cost_c, verify_c)
quietly summarize completed
local c_var=(r(N)>=10 & r(min)<r(max))
quietly summarize cost_c
local cc_var=(r(min)<r(max))
quietly summarize verify_c
local vv_var=(r(min)<r(max))
if `c_var' & `cc_var' & `vv_var' {
    capture noisily regress completed cost_c verify_c, vce(robust)
    local er=_rc
    emit_th "loss_cost" "loss_aversion" "completed" "cost_c" `er' "reg_failed"
    emit_th "loss_verify" "loss_aversion" "completed" "verify_c" `er' "reg_failed"
}
else {
    emit_th "loss_cost" "loss_aversion" "completed" "cost_c" 2000 "zero_var_or_obs"
    emit_th "loss_verify" "loss_aversion" "completed" "verify_c" 2000 "zero_var_or_obs"
}
restore

* (H) Expected Net Benefit: digital_access & cost_sensitivity on completed
preserve
keep if t==`last' & aware==1 & !missing(completed, digital_c, cost_c)
quietly summarize completed
local c_var=(r(N)>=10 & r(min)<r(max))
quietly summarize digital_c
local dg_var=(r(min)<r(max))
quietly summarize cost_c
local cc_var=(r(min)<r(max))
if `c_var' & `dg_var' & `cc_var' {
    capture noisily regress completed digital_c cost_c, vce(robust)
    local er=_rc
    emit_th "netb_digital" "net_benefit" "completed" "digital_c" `er' "reg_failed"
    emit_th "netb_cost" "net_benefit" "completed" "cost_c" `er' "reg_failed"
}
else {
    emit_th "netb_digital" "net_benefit" "completed" "digital_c" 2000 "zero_var_or_obs"
    emit_th "netb_cost" "net_benefit" "completed" "cost_c" 2000 "zero_var_or_obs"
}
restore

foreach f in rob_res th_res bacon_res {
    frame `f': ds, has(type numeric)
    if "`r(varlist)'"!="" frame `f': format `r(varlist)' %24.16g
}
frame rob_res: export delimited using theory_robust.csv, replace datafmt
frame th_res: export delimited using theory_tests.csv, replace datafmt
frame bacon_res: export delimited using bacon_diag.csv, replace datafmt

file open tdone using theory_complete.txt, write replace
file write tdone "complete"
file close tdone

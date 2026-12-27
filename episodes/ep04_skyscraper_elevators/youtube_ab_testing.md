# YouTube A/B Testing Plan — `ep04_skyscraper_elevators` & Companion Short

## 1. Main Video (`ep04_skyscraper_elevators`, 16:9) — YouTube Studio "Test & Compare"

### A/B/C Thumbnail + Title Matrix
| Variant | Angle | Real-Photo Base | Overlay Text (Thumbnail) | Thumbnail File (`1280x720`) | Paired Title |
|---|---|---|---|---|---|
| **A (Control)** | Paradox / Cable Shear | Macro braided steel elevator cables (`pixabay_1052492.jpg`) + dashed shear line | `STILL SAFE?` | `episodes/ep04_skyscraper_elevators/assets/thumbnail_ab_A_still_safe.png` | `Why Elevators Can't Fall—Even If Every Cable Snaps` |
| **B (Twist)** | Counter-Intuitive Physics | Looking up glass skyscraper elevator shaft (`pixabay_4748202.jpg`) + upward vector arrow | `FALLS UP?` | `episodes/ep04_skyscraper_elevators/assets/thumbnail_ab_B_falls_up.png` | `Why Skyscraper Elevators Actually Fall UP` |
| **C (Mechanism)** | Curiosity / Fail-Safe | Eiffel Tower giant steel lift wheel (`openverse_5478d053...jpg`) | `ZERO POWER` | `episodes/ep04_skyscraper_elevators/assets/thumbnail_ab_C_zero_power.png` | `4 Hidden Traps That Stop Elevators From Falling` |

### Test Protocol (YouTube Studio -> Details -> Thumbnail -> Test & compare)
1. **Phase 1 — Thumbnail Test (48–72 hours):**
   - Upload `thumbnail_ab_A_still_safe.png`, `thumbnail_ab_B_falls_up.png`, and `thumbnail_ab_C_zero_power.png` simultaneously using Variant A's title (`Why Elevators Can't Fall—Even If Every Cable Snaps`).
   - Wait until YouTube Studio reports a statistically confident winner based on **Watch Time Share** (not CTR alone—avoid clickbait drop-offs in the first 30 seconds).
2. **Phase 2 — Title Test (next 48 hours):**
   - Keep the winning thumbnail from Phase 1 and run YouTube's Title Test (or swap between the winning angle's title and `Why Skyscraper Elevators Actually Fall UP` / `4 Hidden Traps That Stop Elevators From Falling`).
   - **Success Criteria:** `CTR >= 6.0%` on Browse/Suggested, `Average Percentage Viewed >= 45%`, and `First 30s Retention >= 70%`.

---

## 2. Companion Short (`ep04_short01_why_elevators_fall_up`, 9:16) — Feed Retention & Title A/B Plan

### Variants
| Variant | Title | Real-Photo Base | Cover Frame (`1080x1920`) | Hook Angle |
|---|---|---|---|---|
| **A (Primary)** | `Why Elevators Fall UP (Not Down) #Shorts` | B&W skyscraper canyon (`pixabay_8416953.jpg`) + upward arrow | `episodes/ep04_short01_why_elevators_fall_up/assets/short_cover_A_fall_up.png` (`FALLS UP?`) | Direct paradox promise |
| **B (Challenger)** | `If Elevator Brakes Fail, You Don't Fall Down #Shorts` | Sears Tower brushed-gold elevator doors (`wikimedia_159590600.jpg`) | `episodes/ep04_short01_why_elevators_fall_up/assets/short_cover_B_cut_power.png` (`CUT POWER`) | Second-person scenario |

### Funnel & Decision Rules
1. **Related Video Link (Mandatory):** In YouTube Studio -> Shorts Details -> **Related Video**, link `ep04_short01_why_elevators_fall_up` directly to `ep04_skyscraper_elevators` (`Why Elevators Can't Fall—Even If Every Cable Snaps`).
2. **Pinned Comment:** Pin the question from `youtube_package.md` plus a direct pointer to the Related Video link below.
3. **Decision Thresholds (after 2,000+ Shorts feed impressions):**
   - **Viewed vs. Swiped Away:** Target `>= 72%` Viewed. If `< 65%` after 24h, switch Title A -> Title B and select `short_cover_B_cut_power.png` on mobile upload.
   - **Average Percentage Viewed:** Target `>= 95%` (for a `24.38s` Short, loop retention often reaches `98%–115%`).

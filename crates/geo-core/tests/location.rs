//! SIMD-0674 conformance: the four published test vectors, the `dist2`
//! values, the validity check and its edge cases.

use geo_core::{dist2, is_valid_location, surface_q, Location, MAX_COORD};

// Published in the SIMD's test vector table.
const FRA: Location = Location::new(4_051_542, 618_526, 4_870_645);
const LON: Location = Location::new(3_977_778, 0, 4_969_055);
const NYC: Location = Location::new(1_333_729, -4_654_333, 4_138_065);
const TYO: Location = Location::new(-3_955_214, 3_355_452, 3_699_409);

const A2: u64 = 40_680_631_590_769;
const TOL: u64 = 12_756_274_000;

#[test]
fn q_deviations_match_the_simd_table() {
    let cases = [
        (FRA, 116_387_798u64),
        (LON, 122_847_190),
        (NYC, 87_098_983),
        (TYO, 72_402_516),
    ];
    for (loc, deviation) in cases {
        assert_eq!(surface_q(&loc).abs_diff(A2), deviation, "{loc:?}");
    }
}

#[test]
fn dist2_matches_the_simd_values() {
    assert_eq!(dist2(&FRA, &NYC), 35_726_222_993_250);
    assert_eq!(dist2(&FRA, &TYO), 72_970_699_340_708);
    assert_eq!(dist2(&FRA, &FRA), 0);
    assert_eq!(dist2(&FRA, &NYC), dist2(&NYC, &FRA));
}

#[test]
fn origin_is_invalid() {
    let origin = Location::new(0, 0, 0);
    assert!(!is_valid_location(&origin));
    assert_eq!(surface_q(&origin), 0);
    assert_eq!(surface_q(&origin).abs_diff(A2), A2);
}

#[test]
fn validity_edge_cases_match_the_simd_table() {
    let valid = [
        Location::new(MAX_COORD, 0, 0),
        Location::new(0, -MAX_COORD, 0),
        Location::new(4_875_666, 4_113_547, 2),
        Location::new(4_846_432, 4_144_873, 4),
        FRA,
        LON,
        NYC,
        TYO,
    ];
    for loc in valid {
        assert!(is_valid_location(&loc), "{loc:?} should be valid");
    }

    let invalid = [
        Location::new(MAX_COORD + 1, 0, 0),
        Location::new(0, -(MAX_COORD + 1), 0),
        Location::new(4_719_095, 4_292_264, 7),
        Location::new(4_554_754, 4_463_417, 19),
        Location::new(i32::MIN, 0, 0),
        Location::new(0, i32::MAX, 0),
    ];
    for loc in invalid {
        assert!(!is_valid_location(&loc), "{loc:?} should be rejected");
    }
}

#[test]
fn tolerance_boundaries_are_exact() {
    // q - A2 = TOL exactly, and TOL + 1.
    let at = Location::new(4_875_666, 4_113_547, 2);
    assert_eq!(surface_q(&at) as i128 - A2 as i128, TOL as i128);
    let over = Location::new(4_719_095, 4_292_264, 7);
    assert_eq!(surface_q(&over) as i128 - A2 as i128, TOL as i128 + 1);

    // A2 - q = TOL exactly, and TOL + 1.
    let below = Location::new(4_846_432, 4_144_873, 4);
    assert_eq!(A2 as i128 - surface_q(&below) as i128, TOL as i128);
    let below_over = Location::new(4_554_754, 4_463_417, 19);
    assert_eq!(A2 as i128 - surface_q(&below_over) as i128, TOL as i128 + 1);
}

#[test]
fn dist2_stays_below_2_48_for_valid_locations() {
    // The furthest two points on the ellipsoid are antipodal on the long axis:
    // (M,0,0) and (-M,0,0), giving 4*M^2 = 1.63e14 < 2^48. This is the bound
    // the SIMD relies on; it is why coordinates must be validated on load.
    let a = Location::new(MAX_COORD, 0, 0);
    let b = Location::new(-MAX_COORD, 0, 0);
    let max = dist2(&a, &b);
    assert_eq!(max, 4 * (MAX_COORD as u64).pow(2));
    assert!(max < 1u64 << 48);
}

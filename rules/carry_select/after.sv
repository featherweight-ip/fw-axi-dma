begin
    bit [$W-1:0]  $new.x, $new.y;
    bit [$S:0]    $new.lo;
    bit [$K-$S:0] $new.mid;
    $new.x   = $W'($a);
    $new.y   = $W'($b);
    $new.lo  = {1'b0, $new.x[$S-1:0]} + {1'b0, $new.y[$S-1:0]};
    $new.mid = {1'b0, $new.x[$K-1:$S]} + {1'b0, $new.y[$K-1:$S]};
    if ($new.lo[$S]) $new.mid = {1'b0, $new.x[$K-1:$S]} + {1'b0, $new.y[$K-1:$S]} + 1'b1;
    $r <= {$new.mid[$K-$S] ? $new.x[$W-1:$K] + 1'b1 : $new.x[$W-1:$K], $new.mid[$K-$S-1:0], $new.lo[$S-1:0]};
end

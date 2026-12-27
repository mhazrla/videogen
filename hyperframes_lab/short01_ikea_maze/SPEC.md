GOAL:    Viewer feels the shock of realizing IKEA's store layout is engineered to turn a $5 errand into a $147 haul.
OUTPUT:  HyperFrames, 1080 x 1920, 30 fps
TIME:    ~39s x 30 fps = ~1170 frames (locked to assets/vo.wav duration + 0.8s tail)
LOOK:    ground #F4F1EA blueprint paper with 48px #0058A3 grid at 0.12 opacity and 2% paper grain;
         ink #141414, brand blue #0058A3, highlighter accent #FFDB00 (keywords & path), trap accent #D62828 (receipt & pain dip);
         display face Archivo Black (56-160px, -2% tracking), body face Inter (32-44px), mono face JetBrains Mono (26-34px);
         medium: architectural blueprint paper + taped real-photo cutouts (10px #FFFFFF border, 1.5deg-3deg tilt, 0 14px 30px rgba(20,20,20,0.22) shadow, semi-transparent masking tape)
OBJECTS: IKEA showroom cutout, shopping cart/aisle cutout, bistro/exit cutout, 12-room SVG floorplan with 50-ft baffle turns, hidden shortcut door hinge, Peak-End emotional curve, thermal receipt ($5 lamp -> $147.80 total)
MOTION:  enter: power3.out (0.28s-0.38s); draw: power2.inOut (0.6s-1.2s); stamp/pop: back.out(1.4) (0.25s); exit: power2.in (0.18s)
SAFE:    9:16 Shorts safe band x=120..888, y=288..1248 (captions strictly inside y=1110..1235, width <= 760px)
BANNED:  black void frames, glowing orbs/neon/particles, purple/blue mesh gradients, floating 3-card grids, unprompted corner logos, text clipping outside safe zone, AI-generated fake store photos
QA:      Check Frame 0 (visible hook, no black), midpoints of S1-S6, captions readability & safe zone, and final audio loudness (-16 to -14 LUFS)

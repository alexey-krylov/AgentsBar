// Render a menu-row image at 2x density: osascript -l JavaScript menu_icon.js SOURCE OUTPUT [DOT] [TINT]
// DOT and TINT are #RRGGBB or empty; TINT recolours a monochrome (template) logo.
// The logo is 11 pt, two points smaller than the 13 pt status dot: centred on a 16x16 pt canvas alone,
// or after the dot on a 30x16 pt canvas when a colour is given.
ObjC.import("AppKit");

function rgb(color) {
    const hex = parseInt(color.slice(1), 16);
    return $.NSColor.colorWithSRGBRedGreenBlueAlpha(((hex >> 16) & 255) / 255, ((hex >> 8) & 255) / 255, (hex & 255) / 255, 1);
}

function tinted(source, color) {
    const image = $.NSImage.alloc.initWithSize($.NSMakeSize(22, 22));
    image.lockFocus;
    const rect = $.NSMakeRect(0, 0, 22, 22);
    source.drawInRectFromRectOperationFraction(rect, $.NSZeroRect, $.NSCompositingOperationSourceOver, 1);
    rgb(color).setFill;
    $.NSRectFillUsingOperation(rect, $.NSCompositingOperationSourceAtop);
    image.unlockFocus;
    return image;
}

function run(argv) {
    let source = $.NSImage.alloc.initWithContentsOfFile(argv[0]);
    if (!source || source.isNil()) throw new Error("Unreadable image");
    const color = argv[2] || "";
    if (argv[3]) source = tinted(source, argv[3]);
    const width = color ? 30 : 16;
    const height = 16;
    const rep = $.NSBitmapImageRep.alloc.initWithBitmapDataPlanesPixelsWidePixelsHighBitsPerSampleSamplesPerPixelHasAlphaIsPlanarColorSpaceNameBytesPerRowBitsPerPixel(
        null, width * 2, height * 2, 8, 4, true, false, $.NSCalibratedRGBColorSpace, 0, 0);
    rep.setSize($.NSMakeSize(width, height));
    $.NSGraphicsContext.saveGraphicsState;
    const context = $.NSGraphicsContext.graphicsContextWithBitmapImageRep(rep);
    $.NSGraphicsContext.setCurrentContext(context);
    context.setImageInterpolation($.NSImageInterpolationHigh);
    if (color) {
        const fill = rgb(color);
        const dot = $.NSBezierPath.bezierPathWithOvalInRect($.NSMakeRect(1.5, 1.5, 13, 13));
        fill.setFill;
        if (argv[4]) {
            fill.setStroke;
            dot.setLineWidth(1.2);
            dot.stroke;
            if (argv[4] === "unknown") {
                const hook = $.NSBezierPath.bezierPath;
                hook.moveToPoint($.NSMakePoint(5.9, 9.8));
                hook.curveToPointControlPoint1ControlPoint2($.NSMakePoint(10, 9.8), $.NSMakePoint(6, 12.5), $.NSMakePoint(10, 12.5));
                hook.curveToPointControlPoint1ControlPoint2($.NSMakePoint(8, 6.7), $.NSMakePoint(10, 8.3), $.NSMakePoint(8, 8.5));
                hook.setLineWidth(1.4);
                hook.stroke;
                $.NSBezierPath.bezierPathWithOvalInRect($.NSMakeRect(7.2, 4, 1.6, 1.6)).fill;
            }
        } else {
            dot.fill;
            $.NSColor.colorWithSRGBRedGreenBlueAlpha(0, 0, 0, 0.18).setStroke;
            dot.setLineWidth(0.5);
            dot.stroke;
        }
    }
    source.drawInRectFromRectOperationFraction($.NSMakeRect(color ? 17.5 : 2.5, 2.5, 11, 11), $.NSZeroRect, $.NSCompositingOperationSourceOver, 1);
    $.NSGraphicsContext.restoreGraphicsState;
    const data = rep.representationUsingTypeProperties($.NSBitmapImageFileTypePNG, $());
    if (!data.writeToFileAtomically(argv[1], true)) throw new Error("Cannot write image");
}

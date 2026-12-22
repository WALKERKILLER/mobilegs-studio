import 'dart:math' as math;
import 'dart:ui' show ImageFilter;

import 'package:flutter/services.dart';
import 'package:material_ui/material_ui.dart';

const _corner = 28.0;

/// System bar style that lets content run under transparent bars.
SystemUiOverlayStyle barStyle(Brightness brightness) =>
    (brightness == Brightness.dark
            ? SystemUiOverlayStyle.light
            : SystemUiOverlayStyle.dark)
        .copyWith(
          statusBarColor: Colors.transparent,
          systemNavigationBarColor: Colors.transparent,
          systemNavigationBarContrastEnforced: false,
          systemNavigationBarIconBrightness: brightness == Brightness.dark
              ? Brightness.light
              : Brightness.dark,
        );

ThemeData studioTheme(Brightness brightness) {
  final c = ColorScheme.fromSeed(
    seedColor: const Color(0xff336b53),
    brightness: brightness,
    dynamicSchemeVariant: DynamicSchemeVariant.vibrant,
  );
  final base = ThemeData(
    useMaterial3: true,
    colorScheme: c,
    iconButtonTheme: const IconButtonThemeData(
      variant: StyleVariant.material3Expressive,
    ),
    elevatedButtonTheme: const ElevatedButtonThemeData(
      variant: StyleVariant.material3Expressive,
    ),
  );
  final text = base.textTheme;
  const continuous = RoundedSuperellipseBorder(
    borderRadius: BorderRadius.all(Radius.circular(_corner)),
  );
  return base.copyWith(
    textTheme: text.copyWith(
      displaySmall: text.displaySmall?.copyWith(
        fontWeight: FontWeight.w600,
        fontFeatures: const [FontFeature.tabularFigures()],
      ),
      headlineMedium: text.headlineMedium?.copyWith(
        fontWeight: FontWeight.w600,
      ),
      headlineSmall: text.headlineSmall?.copyWith(fontWeight: FontWeight.w600),
      titleLarge: text.titleLarge?.copyWith(fontWeight: FontWeight.w600),
      titleMedium: text.titleMedium?.copyWith(fontWeight: FontWeight.w600),
    ),
    appBarTheme: AppBarTheme(systemOverlayStyle: barStyle(brightness)),
    cardTheme: const CardThemeData(
      margin: EdgeInsets.zero,
      clipBehavior: Clip.antiAlias,
      shape: continuous,
    ),
    dialogTheme: const DialogThemeData(shape: continuous),
    popupMenuTheme: const PopupMenuThemeData(
      shape: RoundedSuperellipseBorder(
        borderRadius: BorderRadius.all(Radius.circular(16)),
      ),
    ),
    inputDecorationTheme: const InputDecorationTheme(
      border: OutlineInputBorder(
        borderRadius: BorderRadius.all(Radius.circular(16)),
      ),
    ),
    snackBarTheme: const SnackBarThemeData(
      behavior: SnackBarBehavior.floating,
      shape: RoundedSuperellipseBorder(
        borderRadius: BorderRadius.all(Radius.circular(16)),
      ),
    ),
    pageTransitionsTheme: const PageTransitionsTheme(
      builders: {
        TargetPlatform.android: PredictiveBackPageTransitionsBuilder(),
      },
    ),
  );
}

/// Soft colour fields behind the content: the light that glass surfaces bend.
class Ambient extends StatelessWidget {
  const Ambient({super.key, required this.child});
  final Widget child;
  @override
  Widget build(BuildContext context) {
    final c = Theme.of(context).colorScheme;
    final dark = Theme.of(context).brightness == Brightness.dark;
    return CustomPaint(
      painter: _AmbientPainter(c.surface, [
        c.primaryContainer.withValues(alpha: dark ? .7 : .75),
        c.tertiaryContainer.withValues(alpha: dark ? .6 : .7),
        c.secondaryContainer.withValues(alpha: dark ? .5 : .6),
      ]),
      child: child,
    );
  }
}

class _AmbientPainter extends CustomPainter {
  _AmbientPainter(this.base, this.fields);
  final Color base;
  final List<Color> fields;
  @override
  void paint(Canvas canvas, Size size) {
    canvas.drawRect(Offset.zero & size, Paint()..color = base);
    final spots = [
      (Offset(size.width * .1, size.height * .02), size.width * .9),
      (Offset(size.width * 1.0, size.height * .3), size.width * .8),
      (Offset(size.width * .05, size.height * .8), size.width * .85),
    ];
    for (final (i, (center, radius)) in spots.indexed) {
      canvas.drawCircle(
        center,
        radius,
        Paint()
          ..shader = RadialGradient(
            colors: [fields[i], fields[i].withValues(alpha: 0)],
          ).createShader(Rect.fromCircle(center: center, radius: radius)),
      );
    }
  }

  @override
  bool shouldRepaint(_AmbientPainter old) =>
      old.base != base || old.fields.toString() != fields.toString();
}

List<double> _saturate(double s) {
  const r = .2126, g = .7152, b = .0722;
  return [
    r * (1 - s) + s, g * (1 - s), b * (1 - s), 0, 0, //
    r * (1 - s), g * (1 - s) + s, b * (1 - s), 0, 0, //
    r * (1 - s), g * (1 - s), b * (1 - s) + s, 0, 0, //
    0, 0, 0, 1, 0,
  ];
}

final _frost = ImageFilter.compose(
  outer: ImageFilter.blur(sigmaX: 24, sigmaY: 24, tileMode: TileMode.mirror),
  inner: ColorFilter.matrix(_saturate(1.6)),
);

/// A liquid-glass surface: frosted, saturated backdrop, tinted body and a lit rim.
class Glass extends StatelessWidget {
  const Glass({
    super.key,
    required this.child,
    this.radius = _corner,
    this.borderRadius,
    this.padding = EdgeInsets.zero,
    this.opaque = false,
    this.shared = false,
  });
  final Widget child;
  final double radius;
  final BorderRadius? borderRadius;
  final EdgeInsetsGeometry padding;

  /// Raises the tint for chrome that carries text over busy content.
  final bool opaque;

  /// Shares one backdrop capture and blur pass with the other shared glass
  /// in the app's [BackdropGroup]. Only for tiles that sit directly on the
  /// ambient background and never overlap each other; floating chrome and
  /// glass over images must read their own backdrop.
  final bool shared;

  @override
  Widget build(BuildContext context) {
    final c = Theme.of(context).colorScheme;
    final dark = Theme.of(context).brightness == Brightness.dark;
    final r = borderRadius ?? BorderRadius.circular(radius);
    final tint = dark ? c.surfaceContainer : c.surfaceContainerLowest;
    final top = (dark ? .52 : .6) + (opaque ? .22 : 0);
    return DecoratedBox(
      decoration: ShapeDecoration(
        shape: RoundedSuperellipseBorder(borderRadius: r),
        shadows: [
          BoxShadow(
            color: c.shadow.withValues(alpha: dark ? .36 : .1),
            blurRadius: 32,
            spreadRadius: -8,
            offset: const Offset(0, 12),
          ),
        ],
      ),
      child: ClipRSuperellipse(
        borderRadius: r,
        child: (shared ? BackdropFilter.grouped : BackdropFilter.new)(
          filter: _frost,
          child: CustomPaint(
            foregroundPainter: _RimPainter(r, dark),
            child: DecoratedBox(
              decoration: BoxDecoration(
                gradient: LinearGradient(
                  begin: Alignment.topLeft,
                  end: Alignment.bottomRight,
                  colors: [
                    tint.withValues(alpha: top),
                    tint.withValues(alpha: top - .14),
                  ],
                ),
              ),
              // Ink from list tiles and buttons must land above the tint.
              child: Material(
                type: MaterialType.transparency,
                child: Padding(padding: padding, child: child),
              ),
            ),
          ),
        ),
      ),
    );
  }
}

class _RimPainter extends CustomPainter {
  _RimPainter(this.radius, this.dark);
  final BorderRadius radius;
  final bool dark;
  @override
  void paint(Canvas canvas, Size size) {
    final rect = (Offset.zero & size).deflate(.5);
    final path = RoundedSuperellipseBorder(borderRadius: radius)
        .getOuterPath(rect);
    const white = Color(0xffffffff);
    canvas.drawPath(
      path,
      Paint()
        ..style = PaintingStyle.stroke
        ..strokeWidth = 1
        ..shader = LinearGradient(
          begin: Alignment.topLeft,
          end: Alignment.bottomRight,
          colors: [
            white.withValues(alpha: dark ? .32 : .95),
            white.withValues(alpha: dark ? .05 : .3),
            white.withValues(alpha: dark ? .16 : .6),
          ],
          stops: const [0, .55, 1],
        ).createShader(rect),
    );
  }

  @override
  bool shouldRepaint(_RimPainter old) =>
      old.radius != radius || old.dark != dark;
}

/// Frosts the pinned top bar only once content slides underneath it.
class FrostedBar extends StatelessWidget {
  const FrostedBar({super.key});
  @override
  Widget build(BuildContext context) {
    final under =
        context
            .dependOnInheritedWidgetOfExactType<FlexibleSpaceBarSettings>()
            ?.isScrolledUnder ==
        true;
    final c = Theme.of(context).colorScheme;
    // AppBar lays out its flexible space loosely; fill the bar explicitly.
    return SizedBox.expand(
      child: AnimatedOpacity(
        opacity: under ? 1 : 0,
        duration: Durations.medium1,
        child: ClipRect(
          child: BackdropFilter(
            filter: ImageFilter.blur(sigmaX: 20, sigmaY: 20),
            child: DecoratedBox(
              decoration: BoxDecoration(
                color: c.surface.withValues(alpha: .72),
                border: Border(
                  bottom: BorderSide(
                    color: c.outlineVariant.withValues(alpha: .5),
                  ),
                ),
              ),
            ),
          ),
        ),
      ),
    );
  }
}

/// A circular glass control for floating chrome.
class GlassButton extends StatelessWidget {
  const GlassButton({
    super.key,
    required this.icon,
    required this.tooltip,
    required this.onPressed,
  });
  final IconData icon;
  final String tooltip;
  final VoidCallback? onPressed;
  @override
  Widget build(BuildContext context) => Glass(
    radius: 24,
    opaque: true,
    child: IconButton(tooltip: tooltip, onPressed: onPressed, icon: Icon(icon)),
  );
}

/// The signature selector: a glass track with a liquid indicator that
/// stretches while it travels between options.
class PillSelector<T> extends StatelessWidget {
  const PillSelector({
    super.key,
    required this.values,
    required this.selected,
    required this.label,
    required this.onChanged,
    this.icon,
    this.itemWidth = 76,
    this.height = 44,
  });
  final List<T> values;
  final T selected;
  final String Function(T) label;
  final IconData Function(T value, bool selected)? icon;
  final ValueChanged<T>? onChanged;
  final double itemWidth, height;

  @override
  Widget build(BuildContext context) {
    final t = Theme.of(context);
    final c = t.colorScheme;
    final index = values.indexOf(selected).toDouble();
    final reduce = MediaQuery.disableAnimationsOf(context);
    return Opacity(
      opacity: onChanged == null ? .5 : 1,
      child: Glass(
        radius: height / 2 + 5,
        opaque: true,
        padding: const EdgeInsets.all(5),
        child: SizedBox(
          width: itemWidth * values.length,
          height: height,
          child: TweenAnimationBuilder<double>(
            tween: Tween(end: index),
            duration: reduce ? Duration.zero : Durations.long1,
            curve: Easing.emphasizedDecelerate,
            builder: (context, at, _) {
              final travel = (at - at.round()).abs();
              final stretch = itemWidth * travel * .7;
              return Stack(
                children: [
                  Positioned(
                    left: at * itemWidth - stretch / 2,
                    top: height * travel * .08,
                    width: itemWidth + stretch,
                    height: height * (1 - travel * .16),
                    child: DecoratedBox(
                      decoration: ShapeDecoration(
                        color: c.secondaryContainer,
                        shape: const StadiumBorder(),
                      ),
                    ),
                  ),
                  Row(
                    children: [
                      for (final (i, v) in values.indexed)
                        _PillItem(
                          width: itemWidth,
                          label: label(v),
                          icon: icon?.call(v, v == selected),
                          selected: v == selected,
                          emphasis: 1 - (at - i).abs().clamp(0, 1),
                          onTap: onChanged == null || v == selected
                              ? null
                              : () {
                                  HapticFeedback.selectionClick();
                                  onChanged!(v);
                                },
                        ),
                    ],
                  ),
                ],
              );
            },
          ),
        ),
      ),
    );
  }
}

class _PillItem extends StatelessWidget {
  const _PillItem({
    required this.width,
    required this.label,
    required this.icon,
    required this.selected,
    required this.emphasis,
    required this.onTap,
  });
  final double width, emphasis;
  final String label;
  final IconData? icon;
  final bool selected;
  final VoidCallback? onTap;
  @override
  Widget build(BuildContext context) {
    final t = Theme.of(context);
    final color = Color.lerp(
      t.colorScheme.onSurfaceVariant,
      t.colorScheme.onSecondaryContainer,
      emphasis.toDouble(),
    );
    final text = Text(
      label,
      maxLines: 1,
      style: (icon == null ? t.textTheme.labelLarge : t.textTheme.labelMedium)
          ?.copyWith(
            color: color,
            fontWeight: selected ? FontWeight.w600 : null,
          ),
    );
    return Semantics(
      button: true,
      selected: selected,
      child: GestureDetector(
        behavior: HitTestBehavior.opaque,
        onTap: onTap,
        child: SizedBox(
          width: width,
          child: Center(
            child: icon == null
                ? text
                : Column(
                    mainAxisSize: MainAxisSize.min,
                    children: [
                      Icon(icon, color: color, size: 22),
                      text,
                    ],
                  ),
          ),
        ),
      ),
    );
  }
}

/// Gives a surface a tactile press: it settles to 97% while held.
class Pressable extends StatefulWidget {
  const Pressable({super.key, required this.child, required this.onTap});
  final Widget child;
  final VoidCallback? onTap;
  @override
  State<Pressable> createState() => _PressableState();
}

class _PressableState extends State<Pressable> {
  bool down = false;
  void set(bool value) {
    if (down != value) setState(() => down = value);
  }

  @override
  Widget build(BuildContext context) => Semantics(
    button: widget.onTap != null,
    child: GestureDetector(
      behavior: HitTestBehavior.opaque,
      onTapDown: widget.onTap == null ? null : (_) => set(true),
      onTapUp: (_) => set(false),
      onTapCancel: () => set(false),
      onTap: widget.onTap == null
          ? null
          : () {
              HapticFeedback.lightImpact();
              widget.onTap!();
            },
      child: AnimatedScale(
        scale: down ? .97 : 1,
        duration: Durations.short3,
        curve: Easing.standard,
        child: widget.child,
      ),
    ),
  );
}

/// Fades and lifts content in once, staggered by [order].
class Reveal extends StatelessWidget {
  const Reveal({super.key, required this.order, required this.child});
  final int order;
  final Widget child;
  @override
  Widget build(BuildContext context) {
    if (MediaQuery.disableAnimationsOf(context)) return child;
    final delay = math.min(order, 6) * 60;
    return TweenAnimationBuilder<double>(
      tween: Tween(begin: 0, end: 1),
      duration: Duration(milliseconds: 420 + delay),
      curve: Interval(
        delay / (420 + delay),
        1,
        curve: Easing.emphasizedDecelerate,
      ),
      builder: (_, v, child) => Opacity(
        opacity: v,
        child: Transform.translate(
          offset: Offset(0, (1 - v) * 16),
          child: child,
        ),
      ),
      child: child,
    );
  }
}

/// A modal bottom sheet rendered as a floating glass panel.
Future<T?> showGlassSheet<T>(BuildContext context, WidgetBuilder builder) {
  final c = Theme.of(context).colorScheme;
  return showModalBottomSheet<T>(
    context: context,
    isScrollControlled: true,
    useSafeArea: true,
    backgroundColor: Colors.transparent,
    elevation: 0,
    barrierColor: c.scrim.withValues(alpha: .24),
    builder: (ctx) => Padding(
      padding: EdgeInsets.fromLTRB(
        8,
        0,
        8,
        8 +
            math.max(
              MediaQuery.viewInsetsOf(ctx).bottom,
              MediaQuery.paddingOf(ctx).bottom,
            ),
      ),
      child: Glass(
        radius: 36,
        opaque: true,
        child: Column(
          mainAxisSize: MainAxisSize.min,
          crossAxisAlignment: CrossAxisAlignment.stretch,
          children: [
            Center(
              child: Container(
                margin: const EdgeInsets.symmetric(vertical: 12),
                width: 36,
                height: 4,
                decoration: ShapeDecoration(
                  color: Theme.of(ctx).colorScheme.onSurfaceVariant
                      .withValues(alpha: .4),
                  shape: const StadiumBorder(),
                ),
              ),
            ),
            Flexible(child: builder(ctx)),
          ],
        ),
      ),
    ),
  );
}

/// Prompts for a single line of text and owns its [TextEditingController] until
/// the dialog route finishes closing and disposes the field.
Future<String?> showPromptDialog(
  BuildContext context, {
  required String title,
  required String action,
  required String label,
  String? body,
  String? hint,
  String? suffix,
  String initial = '',
  int? maxLength,
  TextInputType? keyboardType,
}) => showDialog<String>(
  context: context,
  builder: (_) => _PromptDialog(
    title: title,
    action: action,
    label: label,
    body: body,
    hint: hint,
    suffix: suffix,
    initial: initial,
    maxLength: maxLength,
    keyboardType: keyboardType,
  ),
);

class _PromptDialog extends StatefulWidget {
  const _PromptDialog({
    required this.title,
    required this.action,
    required this.label,
    this.body,
    this.hint,
    this.suffix,
    this.initial = '',
    this.maxLength,
    this.keyboardType,
  });
  final String title, action, label, initial;
  final String? body, hint, suffix;
  final int? maxLength;
  final TextInputType? keyboardType;
  @override
  State<_PromptDialog> createState() => _PromptDialogState();
}

class _PromptDialogState extends State<_PromptDialog> {
  late final field = TextEditingController(text: widget.initial);

  @override
  void dispose() {
    field.dispose();
    super.dispose();
  }

  void submit() => Navigator.pop(context, field.text);

  @override
  Widget build(BuildContext context) {
    final input = TextField(
      controller: field,
      autofocus: true,
      maxLength: widget.maxLength,
      keyboardType: widget.keyboardType,
      decoration: InputDecoration(
        labelText: widget.label,
        hintText: widget.hint,
        suffixText: widget.suffix,
      ),
      onSubmitted: (_) => submit(),
    );
    return AlertDialog(
      title: Text(widget.title),
      content: widget.body == null
          ? input
          : Column(
              mainAxisSize: MainAxisSize.min,
              crossAxisAlignment: CrossAxisAlignment.start,
              children: [Text(widget.body!), const SizedBox(height: 16), input],
            ),
      actions: [
        TextButton(
          onPressed: () => Navigator.pop(context),
          child: const Text('取消'),
        ),
        FilledButton(onPressed: submit, child: Text(widget.action)),
      ],
    );
  }
}

/// The Material 3 Expressive loading indicator: a shape that morphs and turns.
class ShapeLoader extends StatefulWidget {
  const ShapeLoader({super.key, this.size = 48});
  final double size;
  @override
  State<ShapeLoader> createState() => _ShapeLoaderState();
}

class _ShapeLoaderState extends State<ShapeLoader>
    with SingleTickerProviderStateMixin {
  static final shapes = [
    MaterialShapes.softBurst,
    MaterialShapes.cookie9Sided,
    MaterialShapes.pentagon,
    MaterialShapes.pill,
    MaterialShapes.sunny,
    MaterialShapes.cookie4Sided,
    MaterialShapes.oval,
  ];
  late final controller = AnimationController(
    vsync: this,
    duration: Duration(milliseconds: 650 * shapes.length),
  )..repeat();

  @override
  void dispose() {
    controller.dispose();
    super.dispose();
  }

  @override
  Widget build(BuildContext context) {
    final color = Theme.of(context).colorScheme.primary;
    final indicator = MediaQuery.disableAnimationsOf(context)
        ? CircularProgressIndicator(color: color)
        : AnimatedBuilder(
            animation: controller,
            builder: (context, _) {
              final t = controller.value * shapes.length;
              final i = t.floor();
              final from = MaterialShapeBorder(
                shape: shapes[i % shapes.length],
              );
              final to = MaterialShapeBorder(
                shape: shapes[(i + 1) % shapes.length],
              );
              final step = Easing.emphasizedDecelerate.transform(t - i);
              return Transform.rotate(
                angle: (i + step) * math.pi / 2,
                child: DecoratedBox(
                  decoration: ShapeDecoration(
                    shape: ShapeBorder.lerp(from, to, step)!,
                    color: color,
                  ),
                ),
              );
            },
          );
    return Semantics(
      label: '正在加载',
      child: SizedBox.square(
        dimension: widget.size,
        child: Padding(
          padding: EdgeInsets.all(widget.size * 5 / 48),
          child: indicator,
        ),
      ),
    );
  }
}

/// An icon set in one of the expressive Material shapes.
class ShapeBadge extends StatelessWidget {
  const ShapeBadge({
    super.key,
    required this.icon,
    required this.shape,
    this.size = 96,
    this.background,
    this.foreground,
  });
  final IconData icon;
  final RoundedPolygon shape;
  final double size;
  final Color? background, foreground;
  @override
  Widget build(BuildContext context) {
    final c = Theme.of(context).colorScheme;
    return DecoratedBox(
      decoration: ShapeDecoration(
        shape: MaterialShapeBorder(shape: shape),
        color: background ?? c.primaryContainer,
      ),
      child: SizedBox.square(
        dimension: size,
        child: Icon(
          icon,
          size: size * 0.4,
          color: foreground ?? c.onPrimaryContainer,
        ),
      ),
    );
  }
}

String formatBytes(int bytes) {
  if (bytes < 1024 * 1024) return '${(bytes / 1024).ceil()} KB';
  return '${(bytes / (1024 * 1024)).toStringAsFixed(1)} MB';
}

/// A short local date such as 12月5日 14:32, from the API's UTC timestamp.
String formatCreated(Object? value) {
  final t = DateTime.tryParse('${value ?? ''}Z'.replaceFirst(' ', 'T'))
      ?.toLocal();
  if (t == null) return '';
  String two(int n) => n.toString().padLeft(2, '0');
  return '${t.month}月${t.day}日 ${two(t.hour)}:${two(t.minute)}';
}

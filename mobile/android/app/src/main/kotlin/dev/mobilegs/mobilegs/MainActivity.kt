package dev.mobilegs.mobilegs

import android.hardware.Sensor
import android.hardware.SensorEvent
import android.hardware.SensorEventListener
import android.hardware.SensorManager
import io.flutter.embedding.android.FlutterActivity
import io.flutter.embedding.engine.FlutterEngine
import io.flutter.plugin.common.EventChannel
import kotlin.math.sqrt

class MainActivity : FlutterActivity() {
    override fun configureFlutterEngine(flutterEngine: FlutterEngine) {
        super.configureFlutterEngine(flutterEngine)
        EventChannel(flutterEngine.dartExecutor.binaryMessenger, "mobilegs/attitude")
            .setStreamHandler(Attitude(getSystemService(SENSOR_SERVICE) as SensorManager))
    }
}

/**
 * Streams the phone's attitude for capture guidance, about 30 times a second, as
 * [x, y, z, w, rotation rate rad/s, linear acceleration m/s², seconds].
 *
 * The game rotation vector fuses gyroscope and gravity without the compass, so
 * heading drifts slowly but never jumps near metal or magnets.
 */
private class Attitude(private val sensors: SensorManager) :
    EventChannel.StreamHandler, SensorEventListener {
    private var sink: EventChannel.EventSink? = null
    private val quaternion = FloatArray(4)
    private var rate = 0.0
    private var acceleration = 0.0
    private var sent = 0L

    override fun onListen(arguments: Any?, events: EventChannel.EventSink) {
        val attitude = sensors.getDefaultSensor(Sensor.TYPE_GAME_ROTATION_VECTOR)
            ?: sensors.getDefaultSensor(Sensor.TYPE_ROTATION_VECTOR)
        if (attitude == null) {
            events.endOfStream()
            return
        }
        sink = events
        listOfNotNull(
            attitude,
            sensors.getDefaultSensor(Sensor.TYPE_GYROSCOPE),
            sensors.getDefaultSensor(Sensor.TYPE_LINEAR_ACCELERATION),
        ).forEach { sensors.registerListener(this, it, SensorManager.SENSOR_DELAY_GAME) }
    }

    override fun onCancel(arguments: Any?) {
        sensors.unregisterListener(this)
        sink = null
    }

    override fun onAccuracyChanged(sensor: Sensor, accuracy: Int) {}

    override fun onSensorChanged(event: SensorEvent) {
        val v = event.values
        when (event.sensor.type) {
            Sensor.TYPE_GYROSCOPE -> rate = sqrt((v[0] * v[0] + v[1] * v[1] + v[2] * v[2]).toDouble())
            Sensor.TYPE_LINEAR_ACCELERATION ->
                acceleration = sqrt((v[0] * v[0] + v[1] * v[1] + v[2] * v[2]).toDouble())
            else -> {
                if (event.timestamp - sent < 33_000_000) return
                sent = event.timestamp
                SensorManager.getQuaternionFromVector(quaternion, v)
                val (w, x, y, z) = quaternion
                sink?.success(
                    doubleArrayOf(
                        x.toDouble(), y.toDouble(), z.toDouble(), w.toDouble(),
                        rate, acceleration, event.timestamp / 1e9,
                    ),
                )
            }
        }
    }
}

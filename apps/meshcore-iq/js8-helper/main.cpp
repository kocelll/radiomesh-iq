// SPDX-License-Identifier: GPL-3.0-or-later
// Standalone receive adapter for the JS8Call decoder and Varicode.
#include "JS8.hpp"
#include "commons.h"
#include "decodedtext.h"
#include "varicode.h"

#include <QCoreApplication>
#include <QFile>
#include <QJsonArray>
#include <QJsonDocument>
#include <QJsonObject>
#include <QTimer>
#include <QtEndian>
#include <cstdio>

struct dec_data dec_data;
std::mutex fftw_mutex;

int main(int argc, char **argv)
{
    QCoreApplication app(argc, argv);
    if (app.arguments().size() != 2) {
        std::fputs("usage: radiomesh-js8 audio.pcm (mono signed LE16, 12000 Hz, 15 seconds)\n", stderr);
        return 2;
    }
    constexpr int count = JS8A_TX_SECONDS * JS8_RX_SAMPLE_RATE;
    QFile file(app.arguments().at(1));
    if (!file.open(QIODevice::ReadOnly) || file.size() != count * 2) {
        std::fputs("invalid JS8 Normal PCM slot\n", stderr);
        return 2;
    }
    const auto pcm = file.readAll();
    if (pcm.size() != count * 2)
        return 2;
    for (int i = 0; i < count; ++i)
        dec_data.d2[i] = qFromLittleEndian<qint16>(pcm.constData() + 2 * i);
    auto &params = dec_data.params;
    params.nsubmodes = 1;
    params.kin = params.kszA = count;
    params.nfa = 200;
    params.nfb = 3000;
    params.nfqso = 1500;
    params.newdat = true;

    JS8::Decoder decoder;
    QJsonArray frames;
    QObject::connect(&decoder, &JS8::Decoder::decodeEvent, &app,
        [&](const JS8::Event::Variant &event) {
            if (const auto *decoded = std::get_if<JS8::Event::Decoded>(&event)) {
                const DecodedText frame(*decoded);
                const auto parts = frame.directedMessage();
                if (frame.frameType() == Varicode::FrameUnknown)
                    return;
                QJsonObject row {
                    {"hz", frame.frequencyOffset()}, {"snr", frame.snr()},
                    {"bits", frame.bits()}, {"text", frame.message()},
                    {"kind", frame.isHeartbeat() ? "heartbeat" : frame.isDirectedMessage()
                        ? "directed" : frame.isCompound() ? "compound" : "data"}
                };
                if (frame.isDirectedMessage()) {
                    const auto command = parts.value(2);
                    row.insert("call", parts.value(0));
                    row.insert("to", parts.value(1));
                    row.insert("buffered", Varicode::isCommandBuffered(command));
                    row.insert("checksum", Varicode::isCommandChecksumed(command));
                } else if (frame.isHeartbeat() || frame.isCompound()) {
                    row.insert("call", frame.compoundCall());
                }
                frames.append(row);
            } else if (std::holds_alternative<JS8::Event::DecodeFinished>(event)) {
                const auto output = QJsonDocument(frames).toJson(QJsonDocument::Compact);
                std::fwrite(output.constData(), 1, output.size(), stdout);
                std::fputc('\n', stdout);
                app.quit();
            }
        });
    decoder.start(QThread::NormalPriority);
    QTimer::singleShot(0, &decoder, &JS8::Decoder::decode);
    const auto result = app.exec();
    decoder.quit();
    return result;
}

#include "advert.hpp"
#include "lora_c_api.h"
#include "mesh_direct.hpp"
#include "meshtastic.hpp"
#include "packet.hpp"
#include <QJsonArray>
#include <QJsonDocument>
#include <QtEndian>
#include <cstring>
#include <optional>
#include <stdexcept>

namespace {
bool looksMeshtastic(const QJsonObject& frame) {
    const auto raw = QByteArray::fromHex(frame.value("raw_hex").toString().toLatin1());
    if (raw.size() <= 16) return false;
    const auto to = qFromLittleEndian<quint32>(raw.constData());
    const auto from = qFromLittleEndian<quint32>(raw.constData() + 4);
    return from != 0 && from != 0xffffffff && to != 0 && to != from;
}

QJsonArray decode(const QJsonObject& request) {
    const auto protocols = request.value("protocols").toArray();
    const bool useMesh = protocols.contains(QStringLiteral("meshcore"));
    const bool useMt = protocols.contains(QStringLiteral("meshtastic"));
    const auto keys = request.value("keys_path").toString();
    MeshTextDecoder mesh(useMesh ? loadMeshChannels(keys) : QList<MeshChannel>{});
    MeshtasticDecoder mt(useMt ? loadMeshtasticChannels(keys) : QList<MeshChannel>{});
    std::optional<MeshDirectDecoder> direct;
    if (useMesh) direct.emplace(keys);

    QJsonArray result;
    for (const auto& value : request.value("frames").toArray()) {
        auto frame = value.toObject();
        QJsonObject meshFrame, mtFrame;
        if (useMesh && meshHeader(frame.value("raw_hex").toString()).valid) {
            meshFrame = frame;
            meshFrame["proto"] = "meshcore";
            meshFrame = decodeMeshAdvert(mesh.enrich(meshFrame));
            direct->observeAdvert(meshFrame);
            meshFrame = direct->enrich(meshFrame);
        }
        if (useMt && looksMeshtastic(frame)) {
            mtFrame = frame;
            mtFrame["proto"] = "meshtastic";
            mtFrame = mt.enrich(mtFrame);
        }

        const bool meshDecoded = meshFrame.value("mc_mac_valid").toBool() ||
                                 meshFrame.value("mc_signature_valid").toBool();
        const bool mtDecoded = mtFrame.value("payload_decoded").toBool();
        if (meshDecoded != mtDecoded) frame = meshDecoded ? meshFrame : mtFrame;
        else if (!meshDecoded && !useMt && !meshFrame.isEmpty()) frame = meshFrame;
        else if (!mtDecoded && !useMesh && !mtFrame.isEmpty() &&
                 frame.value("sync").toString() == "0x2b") frame = mtFrame;
        else if (meshDecoded && mtDecoded) frame["summary"] = "Niejednoznaczne dopasowanie protokołu — RAW";
        result.append(frame);
    }
    return result;
}
}

extern "C" RM_EXPORT char* rm_mesh_decode_json(const char* input) {
    try {
        QJsonObject response;
        try {
            const auto request = QJsonDocument::fromJson(input);
            if (!request.isObject()) throw std::invalid_argument("Niepoprawne żądanie dekodowania.");
            response["frames"] = decode(request.object());
        } catch (const std::exception& error) {
            response["error"] = QString::fromUtf8(error.what());
        }
        const auto json = QJsonDocument(response).toJson(QJsonDocument::Compact);
        auto* output = new char[json.size() + 1];
        std::memcpy(output, json.constData(), json.size() + 1);
        return output;
    } catch (...) {
        return nullptr;
    }
}

extern "C" RM_EXPORT void rm_mesh_free_json(char* output) {
    delete[] output;
}
